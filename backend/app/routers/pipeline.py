import json
import os
from datetime import datetime, timedelta
from typing import Literal
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, defer
from sqlalchemy import and_, not_, exists, func

from app.database import get_db
from app import models, schemas
from app.security import get_current_user
from app.services import apply_guard
from app.services import cover_letter as cover_letter_service
from app.services import matcher, resume_customizer, notifier, usage, rise_index, submitter, pipeline_runner, posting_check, search_terms, match_feedback, interview_auto, resume_facts
from app.services.sources import greenhouse, lever, rss_boards
from app.services import discovery_sources
from app.config import settings

router = APIRouter(tags=["pipeline"])

# An interactive search that has been "running" longer than this is
# treated as dead (its server process restarted mid-run). Used both to
# report such runs as failed and to stop them from blocking a new search.
MATCH_RUN_STALE_MINUTES = 45


# --- Discovery (shared job pool, not per-user) ---

DISCOVERY_STALE_AFTER_MINUTES = 10  # see docstring below for why this exists
# The scheduled cron's own discovery phase is one step INSIDE a batch
# that can legitimately run much longer than a standalone interactive
# discovery pass -- see run_scheduled_matching_batch's docstring for
# why its per-user work is capped rather than uncapped, and the GitHub
# Actions workflow's own 60-minute polling budget. A 10-minute cutoff
# would treat a scheduled run that's still genuinely in progress at
# minute 15 as stale and let an interactive click start a second,
# fully redundant discovery pass right on top of it -- which is the
# concurrent-discovery memory-stacking risk the guard exists to
# prevent in the first place, just via a gap the original guard didn't
# cover (it only ever checked for OTHER interactive runs, never a
# scheduled one). Set comfortably past the workflow's own timeout so a
# genuinely still-running scheduled batch is never mistaken for stale.
SCHEDULED_RUN_STALE_AFTER_MINUTES = 90


@router.post("/pipeline/discover")
def discover(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Any logged-in user can trigger this -- it's idempotent
    (duplicate postings are skipped) and not scoped to just this user
    (the job pool is shared).

    Returns 202 immediately with a run_id and runs the actual work via
    BackgroundTasks, rather than blocking the request on it. This
    used to run inline -- run_discovery makes dozens of sequential
    external HTTP calls (Greenhouse per-company, Lever, RSS, RemoteOK,
    Arbeitnow, Adzuna, USAJobs), which held the "Find new matches"
    button's request open long enough to exceed the platform's
    timeout, producing a 502 the browser reported as a CORS failure.
    Poll GET /pipeline/discover/{run_id} for completion.

    Reuses an already-running discovery pass instead of starting a new
    one, if one was started recently -- either another interactive
    click, OR the scheduled cron's own discovery phase (see
    SCHEDULED_RUN_STALE_AFTER_MINUTES's own comment for why that needs
    a longer staleness window than an interactive run gets). BackgroundTasks
    moved discovery off the request/response timeout budget, but it did
    nothing about MEMORY -- a background task still runs in this same
    process, with this same memory budget. Now that "Find new matches"
    no longer blocks the UI while discovery runs, nothing previously
    stopped several users clicking around the same time (or a click
    landing near the nightly cron's own discovery run) from stacking
    multiple memory-heavy passes on top of each other concurrently,
    which is a real, plausible contributor to this service's
    memory-limit restarts. One pass in flight is enough; a second
    click just rides along with it.

    The staleness cutoffs matter specifically because of what causes
    those same restarts: if a discovery run's process gets killed
    mid-run by an OOM restart, nothing ever gets the chance to mark its
    log row "failed" -- it would sit at "running" forever, and without
    a cutoff, that single stuck row would permanently block every
    future discovery attempt from ever starting again."""
    interactive_cutoff = datetime.utcnow() - timedelta(minutes=DISCOVERY_STALE_AFTER_MINUTES)
    scheduled_cutoff = datetime.utcnow() - timedelta(minutes=SCHEDULED_RUN_STALE_AFTER_MINUTES)
    already_running = db.query(models.ScheduledRunLog).filter(
        models.ScheduledRunLog.status == "running",
        (
            (models.ScheduledRunLog.run_type == "interactive_discover") & (models.ScheduledRunLog.started_at >= interactive_cutoff)
        ) | (
            (models.ScheduledRunLog.run_type == "scheduled_run") & (models.ScheduledRunLog.started_at >= scheduled_cutoff)
        ),
    ).first()
    if already_running is not None:
        return JSONResponse(status_code=202, content={"status": "started", "run_id": already_running.id})

    log = models.ScheduledRunLog(run_type="interactive_discover", status="running")
    db.add(log)
    db.commit()
    db.refresh(log)

    background_tasks.add_task(pipeline_runner.run_discovery_background, log.id)

    return JSONResponse(status_code=202, content={"status": "started", "run_id": log.id})


@router.get("/pipeline/discover/{run_id}")
def discover_status(
    run_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Polled by the dashboard after POST /pipeline/discover returns
    202. Not scoped to the requesting user's own run specifically
    (discovery isn't per-user data, and there's nothing sensitive in
    the result -- just counts of jobs pulled per source) -- any
    logged-in user checking any valid run_id is fine, same trust level
    as being able to trigger a new discovery run in the first place."""
    log = db.query(models.ScheduledRunLog).filter_by(id=run_id, run_type="interactive_discover").first()
    if log is None:
        raise HTTPException(status_code=404, detail="No discovery run with that id.")

    return {
        "run_id": log.id,
        "status": log.status,
        "result": json.loads(log.result_json) if log.result_json else None,
        "error": log.error,
    }


# --- Matching + tailoring for the current user ---

@router.post("/pipeline/match")
def match_and_tailor(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Returns 202 immediately with a run_id and does the actual
    matching via BackgroundTasks, rather than blocking the request on
    it. This used to run inline -- run_matching_for_user scores every
    unseen job with a real, sequential Claude API call, which for most
    runs (a tier's normal per-click cap) stayed under the platform's
    request timeout, but NOT for a "welcome search" specifically (a
    brand-new account's deliberately deeper first-ever run, see
    models.User.used_welcome_search) -- up to 100 sequential API
    calls, long enough in practice to 502 before a synchronous
    response could ever be sent, which the browser reports as a CORS
    failure (Render's own timeout page carries no CORS headers). Same
    fix, same reasoning, as POST /pipeline/discover already got for
    the identical underlying problem -- see that endpoint's and
    run_single_user_matching_background's docstrings. Poll
    GET /pipeline/match/{run_id} for completion."""
    if not user.resume_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume before running matching.")

    # A search profile is best, but a default resume with readable job titles
    # is enough to search by.
    has_active_profile = db.query(models.SearchProfile).filter_by(user_id=user.id, active=True).first()
    if not has_active_profile and not search_terms.implicit_profile(user.resume_text, user.location):
        raise HTTPException(
            status_code=400,
            detail="Add at least one active search profile first (we couldn't find a job title on your resume to search by).",
        )

    # One search at a time per person. Each run scores up to 100 jobs
    # with real Claude calls, so a double click, a second tab or a
    # retry-after-timeout would otherwise double the spend for no
    # benefit. Runs older than the stale cutoff (see match_status) are
    # ignored -- they died with a server restart and must not lock the
    # person out.
    stale_cutoff = datetime.utcnow() - timedelta(minutes=MATCH_RUN_STALE_MINUTES)

    def _earlier_running_run(before_id: int | None = None):
        q = db.query(models.ScheduledRunLog).filter(
            models.ScheduledRunLog.run_type == "interactive_match",
            models.ScheduledRunLog.status == "running",
            models.ScheduledRunLog.user_id == user.id,
            models.ScheduledRunLog.started_at > stale_cutoff,
        )
        if before_id is not None:
            q = q.filter(models.ScheduledRunLog.id < before_id)
        return q.first()

    already_msg = ("A search is already running for your account. "
                   "Give it a few minutes — new matches will show up in your Applications tab.")
    if _earlier_running_run() is not None:
        raise HTTPException(status_code=409, detail=already_msg)

    log = models.ScheduledRunLog(run_type="interactive_match", status="running", user_id=user.id)
    db.add(log)
    db.commit()
    db.refresh(log)

    # Two requests landing at the same instant can both pass the check
    # above; the one with the later id backs out here.
    if _earlier_running_run(before_id=log.id) is not None:
        db.delete(log)
        db.commit()
        raise HTTPException(status_code=409, detail=already_msg)

    background_tasks.add_task(pipeline_runner.run_single_user_matching_background, log.id, user.id)

    return JSONResponse(status_code=202, content={"status": "started", "run_id": log.id})


@router.get("/pipeline/match/{run_id}")
def match_status(
    run_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Polled by the dashboard after POST /pipeline/match returns 202.
    Scoped to run_type="interactive_match" only (same as discover_status
    above) -- not further scoped to the requesting user's own run,
    same trust level reasoning as discover_status: nothing sensitive
    in a status/result payload that a logged-in user couldn't already
    see some version of."""
    log = db.query(models.ScheduledRunLog).filter_by(id=run_id, run_type="interactive_match").first()
    if log is None:
        raise HTTPException(status_code=404, detail="No match run with that id.")

    # A run lives inside the web process; if that process restarts
    # mid-run (a deploy, a memory restart) nothing ever marks the row
    # finished and it would read "running" forever. No healthy run takes
    # this long, so past the cutoff report it as failed.
    if log.status == "running" and log.started_at and datetime.utcnow() - log.started_at > timedelta(minutes=MATCH_RUN_STALE_MINUTES):
        log.status = "failed"
        log.error = "This search was interrupted (the server restarted while it was running). Please try again."
        log.finished_at = datetime.utcnow()
        db.commit()

    return {
        "run_id": log.id,
        "status": log.status,
        "result": json.loads(log.result_json) if log.result_json else None,
        "error": log.error,
    }


@router.get("/pipeline/near-misses", response_model=list[schemas.NearMissOut])
def get_near_misses(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """The current user's persisted near-misses (see models.NearMissResult)
    -- lets the dashboard show 'what came closest last time' on a fresh
    page load, not only right after a POST /pipeline/match response.
    Empty list is a valid, correct answer (no run yet, or the last run
    found a real match / genuinely nothing close), not an error case.
    """
    rows = db.query(models.NearMissResult, models.Job).join(
        models.Job, models.NearMissResult.job_id == models.Job.id
    ).filter(
        models.NearMissResult.user_id == user.id,
        *pipeline_runner._open_job_filters(),
    ).order_by(
        models.NearMissResult.score.desc()
    ).all()

    return [
        schemas.NearMissOut(
            title=job.title, company=job.company, url=job.url,
            score=nm.score, reason=nm.reason, matched_profile=nm.matched_profile,
            salary_min=job.salary_min, salary_max=job.salary_max,
            salary_currency=job.salary_currency or "", salary_is_predicted=bool(job.salary_is_predicted),
            location_mismatch=bool(nm.location_mismatch),
            found_at=nm.created_at,
        )
        for nm, job in rows
    ]


# --- Applications list + approve/reject ---

def _job_still_open(job: models.Job) -> bool:
    """False when discovery or a page check has marked the posting closed,
    or its own closing date has passed. Unknown counts as open."""
    if job.is_active is False:
        return False
    return not (job.closes_at and job.closes_at < datetime.utcnow() - timedelta(days=1))


def _ensure_posting_open(db: Session, app_row: models.Application, job: models.Job) -> None:
    """Called at the moment of commitment (Approve, Auto-fill, Auto-submit):
    if the posting has closed since it was matched, close the application
    instead of letting the person spend effort on it. Looks at the live page
    at most once an hour per job; if the site won't tell us, the job is kept."""
    closed = not _job_still_open(job)
    if not closed and settings.verify_posting_live and job.url:
        recently = job.live_checked_at and job.live_checked_at > datetime.utcnow() - timedelta(hours=1)
        if not recently:
            verdict = posting_check.check_posting(job.url)
            if verdict is not None:
                job.live_checked_at = datetime.utcnow()
            if verdict is False:
                job.is_active = False
                closed = True
            db.commit()
    if closed:
        app_row.status = "closed"
        app_row.status_updated_at = datetime.utcnow()
        app_row.notes = "This posting has closed, so there is nothing left to apply to."
        db.commit()
        raise HTTPException(status_code=409, detail="This job posting has closed, so we took it off your list.")


def _to_out(app: models.Application, job: models.Job,
            has_resume: bool | None = None, has_letter: bool | None = None) -> schemas.ApplicationOut:
    """has_resume / has_letter let the list endpoint skip loading the stored
    resume file and cover letter just to learn whether they exist."""
    if has_resume is None:
        has_resume = bool(app.tailored_resume_data)
    if has_letter is None:
        has_letter = bool((app.cover_letter or '').strip())
    return schemas.ApplicationOut(
        id=app.id, status=app.status or "pending_approval",
        matched_profile=app.matched_profile or "",
        match_score=app.match_score or 0,
        match_reason=app.match_reason or "",
        tailored_resume_path=app.tailored_resume_path or "",
        notes=app.notes or "",
        created_at=app.created_at or datetime.utcnow(),
        submitted_at=app.submitted_at,
        status_updated_at=app.status_updated_at,
        job_title=job.title or "", job_company=job.company or "",
        job_location=job.location or "", job_url=job.url or "",
        organization_id=app.organization_id,
        organization_logo_url=(app.organization.logo_url or "") if app.organization else "",
        organization_accent_color=(app.organization.accent_color or "") if app.organization else "",
        tailoring_rationale=app.tailoring_rationale or "",
        tailoring_focus=app.tailoring_focus or "",
        tailoring_resume_id=app.tailoring_resume_id,
        has_tailored_resume_data=has_resume,
        has_cover_letter=has_letter,
        salary_min=job.salary_min, salary_max=job.salary_max,
        salary_currency=job.salary_currency or "", salary_is_predicted=bool(job.salary_is_predicted),
        is_archived=bool(app.is_archived), archived_at=app.archived_at,
        job_open=_job_still_open(job),
        fit_note=apply_guard.fit_note(app.match_score or 0, app.status or "pending_approval"),
    )


APPLY_QUEUE_MIN_SCORE = apply_guard.STRETCH
APPLY_QUEUE_MAX = 30


@router.get("/applications/apply-queue", response_model=schemas.ApplyQueueOut)
def apply_queue(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """The person's strongest open matches still waiting to be applied to,
    best first, each with its tailored resume already made. Declared before
    /applications/{application_id} so the path isn't read as an id."""
    rows = db.query(models.Application, models.Job).join(models.Job, models.Application.job_id == models.Job.id).filter(
        models.Application.user_id == user.id,
        models.Application.status.in_(("pending_approval", "approved")),
        models.Application.is_archived.isnot(True),
        models.Application.match_score >= APPLY_QUEUE_MIN_SCORE,
    ).order_by(models.Application.match_score.desc(), models.Application.id.desc()).limit(APPLY_QUEUE_MAX * 2).all()
    items = []
    for a, j in rows:
        if not _job_still_open(j) or not (j.url or "").strip():
            continue
        items.append(schemas.ApplyQueueItem(
            id=a.id, title=j.title, company=j.company, location=j.location or "", url=j.url,
            match_score=a.match_score or 0, match_reason=a.match_reason or "", status=a.status,
            has_resume=bool(a.tailored_resume_data), autopilot_ok=submitter.is_supported_ats(j.url)[0],
            note=(a.notes or "") if (a.notes or "").startswith("Autopilot") else "",
        ))
        if len(items) >= APPLY_QUEUE_MAX:
            break
    week = datetime.utcnow() - timedelta(days=7)
    applied = db.query(models.Application).filter(
        models.Application.user_id == user.id, models.Application.submitted_at.isnot(None), models.Application.submitted_at > week).count()
    auto = db.query(models.Application).filter(
        models.Application.user_id == user.id, models.Application.auto_applied_at.isnot(None), models.Application.auto_applied_at > week).count()
    return schemas.ApplyQueueOut(items=items, applied_this_week=applied, autopilot_applied_this_week=auto)


@router.post("/applications/apply-queue/clear")
def clear_apply_queue(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Empties the Apply queue in one step: every match still waiting is
    archived (not deleted, so each can be restored from Archived). Anything
    already applied to, interviewing or rejected is left alone."""
    rows = db.query(models.Application).filter(
        models.Application.user_id == user.id,
        models.Application.status.in_(("pending_approval", "approved")),
        models.Application.is_archived.isnot(True),
    ).all()
    now = datetime.utcnow()
    for a in rows:
        a.is_archived = True
        a.archived_at = now
    db.commit()
    return {"cleared": len(rows)}


@router.get("/applications", response_model=list[schemas.ApplicationOut])
def list_applications(
    status: str | None = None,
    archived: bool = False,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """archived=False (the default) excludes archived applications --
    every existing status tab (All/Awaiting review/Approved/etc) keeps
    working exactly as before with zero frontend changes required,
    since archiving something now makes it disappear from all of them
    automatically. archived=True is the inverse -- shows ONLY archived
    applications, for a dedicated Archived view.
    """
    # The stored resume files, cover letters and job descriptions are big
    # and this list never shows them, so they are not loaded here: two
    # cheap flags say whether a resume / letter exists. Loading them for
    # every row made each page view cost tens of MB on a small server.
    has_resume = func.coalesce(func.length(models.Application.tailored_resume_data), 0) > 0
    has_letter = func.coalesce(func.length(models.Application.cover_letter), 0) > 0
    q = db.query(models.Application, models.Job, has_resume, has_letter).join(
        models.Job, models.Application.job_id == models.Job.id
    ).options(
        defer(models.Application.tailored_resume_data),
        defer(models.Application.cover_letter),
        defer(models.Application.fit_score_data),
        defer(models.Application.networking_data),
        defer(models.Application.company_brief_data),
        defer(models.Job.description),
    ).filter(
        models.Application.user_id == user.id,
        models.Application.is_archived == archived,
        models.Application.deleted_at.is_(None),
    )
    if status:
        q = q.filter(models.Application.status == status)
    # Newest first, so a job just found or added is at the top; ties by match score.
    q = q.order_by(models.Application.created_at.desc(), models.Application.match_score.desc(), models.Application.id.desc())
    return [_to_out(app, job, bool(r), bool(c)) for app, job, r, c in q.all()]


def _base_resume(db: Session, user: models.User, resume_id: int | None) -> tuple[str, int | None]:
    """The text to build from: the saved resume the person picked, or their
    default. A resume that isn't theirs is reported as not found."""
    if resume_id is None:
        return user.resume_text or "", None
    r = db.query(models.Resume).filter_by(id=resume_id, user_id=user.id).first()
    if not r:
        raise HTTPException(status_code=404, detail="That resume wasn't found. Pick one from your list.")
    return r.resume_text or "", r.id


@router.post("/applications/import", response_model=schemas.ApplicationOut)
def import_job(
    payload: schemas.ImportJobIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Add a job the person found elsewhere (Indeed, LinkedIn, a careers
    page) by pasting its text. Riseply scores it against their resume and
    tailors the resume for it, then it shows up in Applications like any
    other match. The job is private to this person: it is never matched
    to anyone else. Scoring counts as one match and tailoring as one
    tailored resume, same as everywhere else."""
    import time
    base_text, base_id = _base_resume(db, user, payload.resume_id)
    if not base_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume first, so Riseply has something to tailor.")

    description = payload.description.strip()
    title, company, location = payload.title.strip(), payload.company.strip(), payload.location.strip()
    if not (title and company):
        basics = matcher.extract_job_basics(description)
        title = title or basics["title"]
        company = company or basics["company"]
        location = location or basics["location"]
    if not title:
        raise HTTPException(status_code=422, detail="We couldn't find the job title in that text. Type it in and try again.")
    company = company or "Company not stated"

    url = payload.url.strip()
    if url and not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="The job link should start with http:// or https://")

    if url:
        already = db.query(models.Application.id).join(models.Job, models.Application.job_id == models.Job.id).filter(
            models.Application.user_id == user.id, models.Job.url == url,
            models.Application.deleted_at.is_(None),
        ).first()
        if already:
            raise HTTPException(status_code=409, detail="You already have this job in your applications. Look for it under All, or Archived.")

    usage.check_and_increment(db, user, "match", 1)
    job_dict = {"title": title, "company": company, "location": location, "url": url, "description": description}
    profile_rows = db.query(models.SearchProfile).filter_by(user_id=user.id, active=True).all()
    try:
        if profile_rows:
            profiles = [{
                "name": p.name, "titles": json.loads(p.titles), "locations": json.loads(p.locations),
                "seniority": json.loads(p.seniority), "min_match_score": p.min_match_score,
                "exclude_companies": json.loads(p.exclude_companies),
                "keywords_required": json.loads(p.keywords_required),
                "keywords_excluded": json.loads(p.keywords_excluded), "active": p.active,
            } for p in profile_rows]
            # The person chose this job, so where it is and how far it sits from
            # their resume are not reasons to skip it; the score just says so.
            best = matcher.best_profile_match(job_dict, base_text, profiles, ignore_location=True, ignore_fit=True)
            profile_name, score, reason = best["profile_name"], best["score"], best["reason"]
            if profile_name is None:  # every profile excludes this company: score it anyway
                result = matcher.score_job(base_text, job_dict, {"min_match_score": 60, "ignore_location": True})
                profile_name, score, reason = "From your resume", result["score"], result["reason"]
        else:
            result = matcher.score_job(base_text, job_dict, {"min_match_score": 60, "ignore_location": True})
            profile_name, score, reason = "From your resume", result["score"], result["reason"]
    except Exception as e:
        usage.decrement(db, user.id, "match", 1)
        print(f"[import-job] scoring failed for user {user.id}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't read that job right now. Try again shortly.")

    job = models.Job(
        source="imported", external_id=f"imported-{user.id}-{int(time.time() * 1000)}",
        company=company, title=title, location=location, url=url, description=description,
        discovered_at=datetime.utcnow(), last_seen_at=datetime.utcnow(), is_active=True,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    application = models.Application(
        user_id=user.id, job_id=job.id, matched_profile=profile_name, match_score=score,
        match_reason=reason, status="pending_approval",
        tailoring_focus=(payload.focus or "").strip()[:600],
        tailoring_resume_id=base_id,
    )
    if payload.already_applied:
        # Already sent on the employer's site: record it as Submitted and
        # don't spend a tailored resume on a job that is already applied to.
        now = datetime.utcnow()
        application.status = "submitted"
        application.submitted_at = now
        application.status_updated_at = now
        application.notes = "Added after you applied on the employer's site."
        db.add(application)
        db.commit()
        db.refresh(application)
        rise_index.award_points(db, user, "mark_submitted", "Submitted an application")
        return _to_out(application, job)
    db.add(application)
    db.commit()
    db.refresh(application)

    try:
        usage.check_and_increment(db, user, "tailor_resume", 1)
        job_dict["matched_profile"], job_dict["match_score"] = profile_name, score
        filename, docx_bytes, rationale = resume_customizer.customize_for_job(
            user.id, base_text, job_dict, application.id, facts=resume_facts.for_prompt(db, user.id),
            focus=application.tailoring_focus,
        )
        application.tailored_resume_path = filename
        application.tailored_resume_data = docx_bytes
        application.tailoring_rationale = rationale
    except HTTPException:
        application.notes = "Resume not tailored: monthly tailoring limit reached. Using your base resume."
    except Exception as e:
        print(f"[import-job] tailoring failed for application {application.id}: {e}")
        usage.decrement(db, user.id, "tailor_resume", 1)
        application.notes = "Resume tailoring failed. Press Re-tailor to try again."
    db.commit()
    db.refresh(application)
    return _to_out(application, job)


@router.get("/applications/{application_id}", response_model=schemas.ApplicationOut)
def get_application(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row
    return _to_out(app_row, job)


@router.get("/applications/{application_id}/tailored-resume")
def download_tailored_resume(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Serves the tailored resume from the database, not the filesystem
    -- Render's web service disk is ephemeral and doesn't survive a
    redeploy, so this document has to live in Postgres to actually
    persist. Replaces the old /files/tailored_resumes/... static mount,
    which silently 404'd for anything generated before the most recent
    deploy."""
    from fastapi.responses import Response

    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_row.tailored_resume_data:
        raise HTTPException(status_code=404, detail="No tailored resume available for this application yet.")

    filename = f"{_resume_stem(db, app_row, user)}.docx"
    return Response(
        content=app_row.tailored_resume_data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _resume_stem(db, app_row, user) -> str:
    """Jane_Doe_Acme: the person's name and the employer, so the file is named for the job."""
    from app.services import resume_pdf
    job = db.get(models.Job, app_row.job_id)
    return resume_pdf.resume_stem(user.full_name, job.company if job else "")


@router.get("/applications/{application_id}/tailored-resume.pdf")
def download_tailored_resume_pdf(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """The tailored resume as a text-based PDF (one column, standard font), made
    from the stored document each time so it matches the .docx and any edits."""
    from fastapi.responses import Response

    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_row.tailored_resume_data:
        raise HTTPException(status_code=404, detail="No tailored resume available for this application yet.")
    try:
        pdf = resume_customizer.build_pdf_from_blocks(resume_customizer.docx_to_blocks(app_row.tailored_resume_data))
    except Exception as e:
        print(f"[resume_customizer] PDF build failed for application {application_id}: {e}")
        raise HTTPException(status_code=422, detail="This resume couldn't be turned into a PDF. Download the Word file instead.")
    stem = _resume_stem(db, app_row, user)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.pdf"'})


class ResumeBlockIn(BaseModel):
    type: Literal["name", "headline", "contact", "heading", "entry", "sub", "bullet", "skills", "text"]
    text: str = Field("", max_length=2500)
    left: str = Field("", max_length=300)
    right: str = Field("", max_length=100)
    label: str = Field("", max_length=100)


class TailoredResumeIn(BaseModel):
    blocks: list[ResumeBlockIn] = Field(max_length=400)


def _resume_preview_payload(app_row: models.Application) -> dict:
    try:
        blocks = resume_customizer.docx_to_blocks(app_row.tailored_resume_data)
    except Exception:
        raise HTTPException(status_code=422, detail="This resume couldn't be previewed. You can still download it.")
    report = resume_customizer.ats_checks(blocks)
    return {
        "filename": app_row.tailored_resume_path or "tailored_resume.docx",
        "blocks": blocks,
        "rationale": app_row.tailoring_rationale or "",
        "pages": report["pages"],
        "ats": report["checks"],
    }


def _own_application_with_resume(db: Session, user: models.User, application_id: int) -> models.Application:
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_row.tailored_resume_data:
        raise HTTPException(status_code=404, detail="No tailored resume available for this application yet.")
    return app_row


@router.get("/applications/{application_id}/tailored-resume/preview")
def preview_tailored_resume(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """The tailored resume as structured blocks (name, headings, roles,
    bullets...) so the app can show it as a page BEFORE the person
    downloads it. Read straight from the stored .docx, so it shows exactly
    what the download contains -- including resumes made before the new
    layout existed."""
    return _resume_preview_payload(_own_application_with_resume(db, user, application_id))


class FitPagesIn(BaseModel):
    pages: int = Field(ge=1, le=2)


@router.post("/applications/{application_id}/tailored-resume/fit")
def fit_tailored_resume(
    application_id: int,
    payload: FitPagesIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Proposes a shorter version of the tailored resume that fits one or
    two pages and keeps the points most relevant to the job. Nothing is
    saved: the person reviews it in the editor and saves it if they like
    it. Costs one tailored-resume use when it has to be shortened (and
    nothing if it already fits, or if the AI step fails)."""
    app_row = _own_application_with_resume(db, user, application_id)
    job = db.get(models.Job, app_row.job_id)
    try:
        blocks = resume_customizer.docx_to_blocks(app_row.tailored_resume_data)
    except Exception:
        raise HTTPException(status_code=422, detail="This resume couldn't be read. Re-tailor it first.")

    max_pages = float(payload.pages)
    if resume_customizer.fits_pages(blocks, max_pages):
        result = resume_customizer.fit_to_pages(blocks, {}, max_pages, use_ai=False)
    else:
        usage.check_and_increment(db, user, "tailor_resume", 1)
        job_dict = {"title": job.title if job else "", "company": job.company if job else "",
                    "description": job.description if job else ""}
        result = resume_customizer.fit_to_pages(blocks, job_dict, max_pages)
        if not result["ai_used"]:
            usage.decrement(db, user.id, "tailor_resume", 1)   # nothing was spent on the AI

    report = resume_customizer.ats_checks(result["blocks"])
    return {
        "blocks": result["blocks"], "pages_before": result["pages_before"], "pages_after": result["pages_after"],
        "fits": result["fits"], "note": result["note"], "pages": report["pages"], "ats": report["checks"],
    }


@router.post("/applications/{application_id}/tailored-resume/humanize")
def humanize_tailored_resume(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Proposes a version whose summary and bullets read like a person wrote
    them. Nothing is saved: the person reviews it in the editor. Only those
    lines can change; every number and tool name is checked. Costs one
    tailored-resume use, refunded if no safe rewrite comes back."""
    app_row = _own_application_with_resume(db, user, application_id)
    job = db.get(models.Job, app_row.job_id)
    try:
        blocks = resume_customizer.docx_to_blocks(app_row.tailored_resume_data)
    except Exception:
        raise HTTPException(status_code=422, detail="This resume couldn't be read. Re-tailor it first.")

    usage.check_and_increment(db, user, "tailor_resume", 1)
    try:
        new_blocks, note = resume_customizer.humanize_blocks(
            blocks, {"title": job.title if job else "", "company": job.company if job else "",
                     "description": job.description if job else ""})
    except ValueError as e:
        usage.decrement(db, user.id, "tailor_resume", 1)
        raise HTTPException(status_code=502, detail=f"{e} Your resume is unchanged. Try again.")
    except Exception:
        usage.decrement(db, user.id, "tailor_resume", 1)
        raise HTTPException(status_code=502, detail="Couldn't rewrite this right now. Try again shortly.")

    report = resume_customizer.ats_checks(new_blocks)
    return {"blocks": new_blocks, "note": note, "pages": report["pages"], "ats": report["checks"]}


@router.put("/applications/{application_id}/tailored-resume")
def save_tailored_resume_edits(
    application_id: int,
    payload: TailoredResumeIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Saves the person's own edits to a tailored resume. The edited
    blocks are rebuilt into the same formatted .docx, so Download gives
    exactly what they saw. Free: no Claude call, nothing metered."""
    app_row = _own_application_with_resume(db, user, application_id)

    blocks = []
    for b in payload.blocks:
        d = b.model_dump()
        if b.type == "entry":
            if not d["left"].strip():
                continue
        elif b.type == "skills":
            if not d["text"].strip():
                continue
        elif not d["text"].strip():
            continue
        blocks.append({k: (v.strip() if isinstance(v, str) else v) for k, v in d.items() if v != "" or k == "type"})
    if not blocks:
        raise HTTPException(status_code=422, detail="Your resume can't be empty. Add some text, or cancel your edits.")

    app_row.tailored_resume_data = resume_customizer.build_docx_from_blocks(blocks)
    db.commit()
    db.refresh(app_row)
    return _resume_preview_payload(app_row)


class CoverLetterIn(BaseModel):
    text: str = Field(max_length=cover_letter_service.MAX_LETTER_CHARS)


def _app_and_job(db: Session, user: models.User, application_id: int):
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    return row


def _resume_blocks_or_none(app_row: models.Application):
    if not app_row.tailored_resume_data:
        return None
    try:
        return resume_customizer.docx_to_blocks(app_row.tailored_resume_data)
    except Exception:
        return None


@router.get("/applications/{application_id}/cover-letter")
def get_cover_letter(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    app_row, job = _app_and_job(db, user, application_id)
    return {"text": app_row.cover_letter or "", "company": job.company, "title": job.title}


@router.post("/applications/{application_id}/cover-letter")
def write_cover_letter(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Writes (or rewrites) the cover letter from the tailored resume and
    the posting. Metered against interview_prep, the same bucket as the
    other 'AI writes career-application material' actions. Replaces any
    earlier letter, so the screen asks before it does that."""
    app_row, job = _app_and_job(db, user, application_id)
    blocks = _resume_blocks_or_none(app_row)
    source = blocks if blocks else (user.resume_text or "")
    if not source:
        raise HTTPException(status_code=400, detail="Add your resume before writing a cover letter.")

    usage.check_and_increment(db, user, "interview_prep", 1)
    try:
        name, _ = cover_letter_service.letterhead(blocks or [], user.full_name or "")
        letter = cover_letter_service.generate(
            source,
            {"title": job.title, "company": job.company, "description": job.description},
            name,
        )
    except ValueError as e:
        usage.decrement(db, user.id, "interview_prep", 1)
        raise HTTPException(status_code=502, detail=f"{e} Try again, or write it yourself.")
    except Exception:
        usage.decrement(db, user.id, "interview_prep", 1)
        raise HTTPException(status_code=502, detail="Couldn't write the cover letter right now. Try again shortly.")

    app_row.cover_letter = letter
    db.commit()
    return {"text": letter, "company": job.company, "title": job.title}


@router.post("/applications/{application_id}/cover-letter/humanize")
def humanize_cover_letter(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Proposes a more natural-sounding version of the letter as it is saved
    right now. Nothing is saved: the person reviews it first. Metered like
    writing a letter, refunded if no safe rewrite comes back."""
    app_row, job = _app_and_job(db, user, application_id)
    if not (app_row.cover_letter or "").strip():
        raise HTTPException(status_code=404, detail="Write a cover letter first.")
    usage.check_and_increment(db, user, "interview_prep", 1)
    try:
        text, note = cover_letter_service.humanize(
            app_row.cover_letter, {"title": job.title, "company": job.company})
    except ValueError as e:
        usage.decrement(db, user.id, "interview_prep", 1)
        raise HTTPException(status_code=502, detail=f"{e} Your letter is unchanged. Try again.")
    except Exception:
        usage.decrement(db, user.id, "interview_prep", 1)
        raise HTTPException(status_code=502, detail="Couldn't rewrite this right now. Try again shortly.")
    return {"text": text, "note": note}


@router.put("/applications/{application_id}/cover-letter")
def save_cover_letter(
    application_id: int,
    payload: CoverLetterIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    app_row, job = _app_and_job(db, user, application_id)
    text = payload.text.replace("\r\n", "\n").strip()
    if not text:
        raise HTTPException(status_code=422, detail="The letter can't be empty. Write a new one instead.")
    app_row.cover_letter = text
    db.commit()
    return {"text": text, "company": job.company, "title": job.title}


@router.get("/applications/{application_id}/cover-letter/download")
def download_cover_letter(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    import re as _re
    from fastapi.responses import Response

    app_row, job = _app_and_job(db, user, application_id)
    if not (app_row.cover_letter or "").strip():
        raise HTTPException(status_code=404, detail="No cover letter for this application yet.")
    name, contact = cover_letter_service.letterhead(_resume_blocks_or_none(app_row) or [], user.full_name or "")
    data = cover_letter_service.build_docx(app_row.cover_letter, name, contact)
    safe = _re.sub(r"[^A-Za-z0-9]+", "_", job.company or "").strip("_") or "Job"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="Cover_Letter_{safe}.docx"'},
    )


@router.post("/applications/{application_id}/retailor", response_model=schemas.ApplicationOut)
def retailor_resume(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    payload: schemas.RetailorIn | None = Body(default=None),
):
    """Regenerates the tailored resume for an existing application --
    mainly for applications whose original tailoring predates the
    switch to storing the document in Postgres (see the commit fixing
    the ephemeral-disk 404 bug) and so have a filename on record but no
    actual data to serve. Also useful any time someone's updated their
    base resume and wants this specific application's tailoring
    refreshed against the new version. Metered the same as the
    original tailoring -- this is a real Claude call, not free."""
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    # The saved resume this job was built from (or a newly picked one); a saved
    # one that has since been deleted falls back to the default.
    want = app_row.tailoring_resume_id
    if isinstance(payload, schemas.RetailorIn) and payload.resume_id is not None:
        want = payload.resume_id
    if want is not None and not db.query(models.Resume.id).filter_by(id=want, user_id=user.id).first():
        if isinstance(payload, schemas.RetailorIn) and payload.resume_id is not None:
            raise HTTPException(status_code=404, detail="That resume wasn't found. Pick one from your list.")
        want = None
    base_text, base_id = _base_resume(db, user, want)
    if not base_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume before re-tailoring.")

    # A new direction replaces the saved one; none given keeps it. Saved only
    # once the resume was actually rebuilt.
    focus = app_row.tailoring_focus or ""
    if isinstance(payload, schemas.RetailorIn) and payload.focus is not None:
        focus = payload.focus.strip()[:600]

    usage.check_and_increment(db, user, "tailor_resume", 1)
    try:
        job_dict = {
            "title": job.title, "company": job.company,
            "location": job.location, "url": job.url, "description": job.description,
            "match_score": app_row.match_score,
        }
        filename, docx_bytes, rationale = resume_customizer.customize_for_job(
            user.id, base_text, job_dict, app_row.id, facts=resume_facts.for_prompt(db, user.id),
            focus=focus,
        )
    except Exception:
        usage.decrement(db, user.id, "tailor_resume", 1)
        raise HTTPException(status_code=502, detail="Couldn't re-tailor this resume right now — try again shortly.")

    app_row.tailored_resume_path = filename
    app_row.tailored_resume_data = docx_bytes
    app_row.tailoring_rationale = rationale
    app_row.tailoring_focus = focus
    app_row.tailoring_resume_id = base_id
    db.commit()
    db.refresh(app_row)
    return _to_out(app_row, job)


@router.post("/applications/{application_id}/keyword-gaps", response_model=schemas.KeywordGapsOut)
def keyword_gaps(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """The concrete, actionable counterpart to a match score -- see
    matcher.analyze_keyword_gaps()'s docstring for why this is a
    separate on-demand call rather than baked into every score. Metered
    against interview_prep -- same bucket as other on-demand 'AI
    analyzes career-application material' actions (question drafting,
    cover letters), not worth its own quota category."""
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if not user.resume_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume before checking keyword gaps.")

    usage.check_and_increment(db, user, "interview_prep", 1)
    try:
        job_dict = {"title": job.title, "company": job.company, "description": job.description}
        result = matcher.analyze_keyword_gaps(user.resume_text, job_dict)
    except Exception as e:
        usage.decrement(db, user.id, "interview_prep", 1)
        print(f"[matcher] Keyword gap analysis failed for application {application_id}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't analyze keyword gaps right now — try again shortly.")

    return schemas.KeywordGapsOut(present=result["present"], missing=result["missing"])


@router.post("/applications/{application_id}/draft-followup", response_model=schemas.FollowupOut)
def draft_followup(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Drafts a short follow-up message for an application that's been
    sitting since submission with no response -- a lot of candidates
    simply forget to follow up, and a nudge plus a drafted starting
    point removes the actual friction (staring at a blank compose box)
    rather than just reminding them to do something they still have to
    figure out how to word. Metered against interview_prep, same
    on-demand-analysis bucket as keyword gaps and cover letters."""
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if not user.resume_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume before drafting a follow-up.")

    usage.check_and_increment(db, user, "interview_prep", 1)
    try:
        days = (datetime.utcnow() - app_row.submitted_at).days if app_row.submitted_at else None
        message = matcher.draft_followup_message(user.resume_text, {
            "title": job.title, "company": job.company, "description": job.description,
        }, days_since_submitted=days)
    except Exception as e:
        usage.decrement(db, user.id, "interview_prep", 1)
        print(f"[matcher] Follow-up drafting failed for application {application_id}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't draft a follow-up right now — try again shortly.")

    return schemas.FollowupOut(message=message)


@router.post("/applications/{application_id}/approve")
def approve_application(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    job = db.get(models.Job, app_row.job_id)
    if job is not None and app_row.status == "pending_approval":
        _ensure_posting_open(db, app_row, job)
    app_row.status = "approved"
    app_row.status_updated_at = datetime.utcnow()
    db.commit()
    rise_index.award_points(db, user, "approve_match", "Reviewed and approved a match")
    return {"status": "approved"}


@router.post("/applications/{application_id}/reject")
def reject_application(
    application_id: int,
    payload: schemas.RejectRequest | None = None,
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user),
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    if payload and payload.reason in match_feedback.REASONS:
        app_row.reject_reason = payload.reason
        app_row.reject_note = match_feedback.clean_note(payload.note)
    app_row.status = "rejected"
    app_row.status_updated_at = datetime.utcnow()
    db.commit()
    rise_index.award_points(db, user, "review_match", "Reviewed a match")
    return {"status": "rejected"}


# --- Archivable pattern (request-handling half -- see models.Application's
# is_archived/archived_at columns for the storage half). Any status --
# rejected, accepted, or still pending -- can be archived; this is
# purely "get this out of my default view," independent of and does
# not change the underlying status. Copy this pair verbatim onto any
# future model that adopts the same pattern. ---

def _wipe_application(app_row: models.Application, now: datetime) -> None:
    """Frees what the application stores (the tailored resume file, the cover
    letter, the written notes) and takes it out of every list. The row itself
    stays so the same job is never matched to this person again."""
    app_row.tailored_resume_data = None
    app_row.tailored_resume_path = ""
    app_row.tailoring_rationale = ""
    app_row.cover_letter = ""
    app_row.notes = ""
    app_row.match_reason = ""
    app_row.is_archived = True
    app_row.deleted_at = now


def _deletable(app_row: models.Application) -> bool:
    return app_row.status == "rejected" and app_row.organization_id is None and app_row.deleted_at is None


@router.post("/applications/delete-rejected")
def delete_all_rejected(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Deletes every rejected job in one go (archived or not)."""
    rows = db.query(models.Application).filter(
        models.Application.user_id == user.id,
        models.Application.status == "rejected",
        models.Application.organization_id.is_(None),
        models.Application.deleted_at.is_(None),
    ).all()
    now = datetime.utcnow()
    for row in rows:
        _wipe_application(row, now)
    db.commit()
    return {"deleted": len(rows)}


@router.delete("/applications/{application_id}")
def delete_application(
    application_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Deletes one rejected job. Only rejected ones: anything you approved or
    applied to is a record you may want later."""
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row or app_row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Application not found")
    if not _deletable(app_row):
        raise HTTPException(status_code=409, detail="Only jobs you rejected can be deleted.")
    _wipe_application(app_row, datetime.utcnow())
    db.commit()
    return {"status": "deleted"}


@router.post("/applications/{application_id}/archive")
def archive_application(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.is_archived = True
    app_row.archived_at = datetime.utcnow()
    db.commit()
    return {"status": "archived"}


@router.post("/applications/{application_id}/unarchive")
def unarchive_application(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.is_archived = False
    app_row.archived_at = None
    db.commit()
    return {"status": "unarchived"}


@router.post("/applications/{application_id}/mark-submitted")
def mark_submitted(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    """Confirms the application was actually sent -- the manual path.
    This is the real effort milestone the Rise Index measures response
    times from, and is also what auto-submit calls internally on a
    successful attempt, so both paths behave identically from here."""
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.status = "submitted"
    now = datetime.utcnow()
    app_row.status_updated_at = now
    app_row.submitted_at = now
    db.commit()
    rise_index.award_points(db, user, "mark_submitted", "Submitted an application")
    return {"status": "submitted"}


@router.get("/applications/{application_id}/auto-submit-eligible")
def check_auto_submit_eligible(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    """Lets the frontend decide whether to show the auto-fill/auto-submit
    buttons at all, without actually launching a browser. Same
    eligibility criteria for both -- they differ only in whether the
    final submit click happens, not in what's allowed to attempt it."""
    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if not settings.auto_submit_enabled:
        return {"eligible": False, "reason": "Auto-submit isn't enabled on this server yet."}
    if app_row.status != "approved":
        return {"eligible": False, "reason": "Only approved applications can be auto-submitted."}

    allowed, reason = submitter.is_supported_ats(job.url)
    return {"eligible": allowed, "reason": reason}


def _build_candidate_dict(user: models.User) -> dict:
    name_parts = (user.full_name or "").split(" ", 1)
    return {
        "first_name": name_parts[0] if name_parts else "",
        "last_name": name_parts[1] if len(name_parts) > 1 else "",
        "full_name": user.full_name or "",
        "email": user.email,
        "phone": user.phone or "",
        "location": user.location or "",
        "linkedin_url": user.linkedin_url or "",
        "portfolio_url": user.portfolio_url or "",
    }


def _run_submitter(app_row: models.Application, job: models.Job, user: models.User, actually_submit: bool) -> dict:
    """Shared by auto-submit and auto-fill -- same guardrails, same
    browser automation, the only difference is whether the final submit
    click happens. submit_application() itself already stops one step
    short of submitting when actually_submit=False (see submitter.py),
    so this is just the shared plumbing around that call: building the
    candidate dict and materializing the tailored resume as a temp file
    for Playwright to upload, since it needs a real file on disk that
    only has to survive this one request."""
    candidate = _build_candidate_dict(user)

    resume_file_path = ""
    if app_row.tailored_resume_data:
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
        tmp.write(app_row.tailored_resume_data)
        tmp.close()
        resume_file_path = tmp.name

    try:
        return submitter.submit_application(job.url, resume_file_path, candidate, actually_submit=actually_submit)
    finally:
        if resume_file_path:
            os.unlink(resume_file_path)


def _get_approved_application_for_submit(db: Session, application_id: int, user: models.User):
    if not settings.auto_submit_enabled:
        raise HTTPException(status_code=503, detail="Auto-submit isn't enabled on this server yet.")

    row = db.query(models.Application, models.Job).join(
        models.Job, models.Application.job_id == models.Job.id
    ).filter(models.Application.id == application_id, models.Application.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if app_row.status != "approved":
        raise HTTPException(status_code=400, detail="Only approved applications can be auto-filled or auto-submitted.")

    allowed, reason = submitter.is_supported_ats(job.url)
    if not allowed:
        raise HTTPException(status_code=400, detail=reason)

    _ensure_posting_open(db, app_row, job)
    return app_row, job


@router.post("/applications/{application_id}/auto-submit")
def auto_submit_application(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    """Attempts to actually fill and submit the application via
    Playwright. Guardrails, in order:
    1. Global settings.auto_submit_enabled kill-switch
    2. Application must already be human-approved
    3. Job URL must be on the ATS allowlist (Greenhouse/Lever only,
       LinkedIn/Indeed explicitly hard-blocked regardless of config)
    Any failure leaves the application in 'approved' with a note
    explaining what happened, rather than silently losing the match."""
    app_row, job = _get_approved_application_for_submit(db, application_id, user)
    result = _run_submitter(app_row, job, user, actually_submit=True)

    if result["status"] == "submitted":
        now = datetime.utcnow()
        app_row.status = "submitted"
        app_row.status_updated_at = now
        app_row.submitted_at = now
        app_row.notes = "Auto-submitted."
        db.commit()
        rise_index.award_points(db, user, "mark_submitted", "Submitted an application (auto-submit)")
        try:
            notifier.notify_submitted(user.notify_email or user.email, {
                "title": job.title, "company": job.company, "url": job.url,
            })
        except Exception as e:
            print(f"[pipeline] Submission confirmation email failed for user {user.id}, application {application_id}: {e}")
        return {"status": "submitted"}

    # needs_manual_review or failed -- leave status as 'approved', record
    # what happened, and let the user know rather than losing the thread
    app_row.notes = f"Auto-submit: {result['detail']}"
    db.commit()
    return {"status": result["status"], "detail": result["detail"]}


@router.post("/applications/{application_id}/mark-interviewing")
def mark_interviewing(
    application_id: int, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db), user: models.User = Depends(get_current_user),
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    newly = app_row.status != "interviewing"
    app_row.status = "interviewing"
    app_row.status_updated_at = datetime.utcnow()
    db.commit()
    if newly:
        # Interview prep + a "here's what to do next" email, in the background.
        background_tasks.add_task(interview_auto.prepare, app_row.id)
    # No points here — landing an interview is an outcome, not effort.
    # We still log the check-in for streak purposes only.
    rise_index.record_activity(db, user)
    return {"status": "interviewing"}


@router.post("/applications/{application_id}/mark-accepted")
def mark_accepted(
    application_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)
):
    app_row = db.query(models.Application).filter_by(id=application_id, user_id=user.id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.status = "accepted"
    app_row.status_updated_at = datetime.utcnow()
    db.commit()
    # No points — an offer is an outcome, not effort. Streak check-in only.
    rise_index.record_activity(db, user)
    return {"status": "accepted"}


# --- Usage summary ---

@router.get("/usage", response_model=schemas.UsageOut)
def get_usage(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    limits = usage.limits_for(user)
    return schemas.UsageOut(
        tier="pro" if usage.is_pro(user) else "free",
        matches_used=usage.get_usage(db, user.id, "match"),
        matches_limit=limits["match"],
        tailored_resumes_used=usage.get_usage(db, user.id, "tailor_resume"),
        tailored_resumes_limit=limits["tailor_resume"],
        interview_preps_used=usage.get_usage(db, user.id, "interview_prep"),
        interview_preps_limit=limits["interview_prep"],
        onboarding_plans_used=usage.get_usage(db, user.id, "onboarding_plan"),
        onboarding_plans_limit=limits["onboarding_plan"],
        job_buddy_messages_used=usage.get_usage(db, user.id, "job_buddy_message"),
        job_buddy_messages_limit=limits["job_buddy_message"],
    )
