"""
The core "find matches for this user" logic, extracted so both the
manual per-user endpoint (POST /pipeline/match, triggered by a click)
and the scheduled batch job (triggered externally on a schedule) run the
EXACT same code path. Two implementations of this would drift apart the
first time either one got a bugfix.
"""
import json
import re
from datetime import datetime, timedelta
from sqlalchemy import not_, or_, and_, func
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from fastapi import HTTPException

from app import models
from app.services import matcher, resume_customizer, notifier, usage, rise_index, sms, discord_notify, posting_check, search_terms, match_feedback, resume_facts
from app.services.sources import greenhouse, lever, rss_boards, adzuna, remoteok, arbeitnow, usajobs, jsearch, jooble, report as source_report
from app.services import discovery_sources
from app.config import settings
from app.services import resume_fit


def _collect_active_location_hints(db: Session) -> list[str]:
    """Every distinct, non-remote location string across every user's
    ACTIVE search profiles -- the location-equivalent of
    _collect_active_search_titles() above, used to pair keywords with
    real place names for Adzuna's `where` filter (see
    fetch_by_keyword_location_pairs()). "Remote" and its synonyms are
    deliberately excluded here -- Adzuna's `where` filter expects an
    actual place name to search near, and passing the literal word
    "remote" to it wouldn't mean anything to that API (the broad,
    keyword-only queries in run_discovery already surface remote
    postings fine on their own, since remote roles show up regardless
    of what `where` value -- or the absence of one -- is used).
    """
    rows = db.query(models.SearchProfile.locations).filter_by(active=True).all()
    seen_lower = set()
    locations = []
    for (locations_json,) in rows:
        try:
            for loc in json.loads(locations_json or "[]"):
                loc = (loc or "").strip()
                if not loc or loc.lower() in seen_lower:
                    continue
                if loc.lower() in matcher._REMOTE_SYNONYMS:
                    continue
                seen_lower.add(loc.lower())
                locations.append(loc)
        except (json.JSONDecodeError, TypeError):
            continue  # a malformed row shouldn't take down discovery for everyone else
    return locations


def _collect_active_search_titles(db: Session) -> list[str]:
    """Every distinct job title across every user's ACTIVE search
    profiles, shared-pool-wide (not per-user -- discovery itself isn't
    tenant-scoped, only matching is). This is what makes discovery follow
    whatever industries people are actually searching for instead of
    being capped at a hand-picked company list: a user whose profile
    targets "Compliance Analyst" or "Store Manager" or "ICU Nurse" makes
    that title a live Adzuna query the very next discovery run, with zero
    code changes needed for that industry.
    """
    rows = db.query(models.SearchProfile.titles).filter_by(active=True).all()
    seen_lower = set()
    titles = []
    for (titles_json,) in rows:
        try:
            for t in json.loads(titles_json or "[]"):
                t = (t or "").strip()
                if t and t.lower() not in seen_lower:
                    seen_lower.add(t.lower())
                    titles.append(t)
        except (json.JSONDecodeError, TypeError):
            continue  # a malformed row shouldn't take down discovery for everyone else

    # People who have a default resume but no active search profile are
    # searched for by the job titles on that resume, so they get jobs the
    # moment they upload one.
    has_profile = db.query(models.SearchProfile.user_id).filter_by(active=True).distinct().subquery()
    resume_rows = db.query(models.User.resume_text).filter(
        models.User.resume_text.isnot(None), models.User.resume_text != "",
        not_(models.User.id.in_(has_profile)),
    ).all()
    for (resume_text,) in resume_rows:
        for t in search_terms.resume_job_titles(resume_text, limit=2):
            if t.lower() not in seen_lower:
                seen_lower.add(t.lower())
                titles.append(t)
    return titles


def _select_keyword_rotation(keywords: list[str], max_per_run: int) -> list[str]:
    """Bounds how many distinct keywords get queried in a single run
    (see adzuna_max_keywords_per_run's docstring in config.py for why),
    while still covering every keyword over time rather than always
    querying the same first N and starving the rest. Stateless by
    design -- no new table to track "which keywords were queried
    last" -- deterministically rotates the starting offset by day of
    year instead, so running this repeatedly across days works through
    the full list, and running it repeatedly within the same day is
    harmless idempotent overlap rather than a bug.
    """
    if len(keywords) <= max_per_run:
        return keywords
    keywords_sorted = sorted(keywords, key=str.lower)
    n = len(keywords_sorted)
    offset = datetime.utcnow().timetuple().tm_yday % n
    return [keywords_sorted[(offset + i) % n] for i in range(max_per_run)]


def _memory_mb() -> dict:
    """This process's current and peak resident memory in MB (Linux only; empty
    elsewhere). Logged through the daily batch so an out-of-memory kill on the
    512 MB Render plan shows which stage was growing, not just that it died."""
    out = {}
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["rss"] = round(int(line.split()[1]) / 1024)
                elif line.startswith("VmHWM:"):
                    out["peak"] = round(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return out


def _log_memory(stage: str) -> dict:
    # Stage ends are the natural moments to give freed pages back.
    if stage.endswith("done") or stage.startswith("after "):
        from app.services import memory_guard
        memory_guard.trim()
    mem = _memory_mb()
    if mem:
        print(f"[mem] {stage}: rss={mem.get('rss')}MB peak={mem.get('peak')}MB")
    return mem


def run_scheduled_matching_batch(db: Session) -> dict:
    """Discovery once, then matching for every user who has a resume
    and at least one active search profile. This is the actual batch
    logic behind POST /internal/scheduled-run -- pulled out into its
    own function (rather than living inline in the router) so it can
    be called from a background task with a session the caller
    controls the lifetime of, same reasoning as this module's docstring
    at the top of the file: one code path, not two that can drift.

    Deliberately synchronous/sequential internally (no concurrency),
    and per-user work is capped at settings.scheduled_run_max_jobs_per_
    user rather than left uncapped -- see that setting's own comment
    for why: this batch runs inside the same process that also answers
    the external scheduler's status-check polling, so an unbounded
    total runtime (which grows with the user base and job pool) can
    exhaust the server's capacity to respond to anything at all, which
    is exactly what started happening as real usage grew. Capping
    bounds the batch's total runtime regardless of how large the user
    base gets; anything not covered in one run is picked up on a later
    one, since already-seen jobs aren't rescored."""
    import gc
    _log_memory("batch start")
    discovery_result = run_discovery(db)
    try:
        discovery_result["recheck"] = recheck_pending_postings(db)
    except Exception as e:  # a failed sweep must never stop the matching run
        print(f"[pipeline] pending-posting recheck failed: {e}")
    db.expire_all()
    gc.collect()
    _log_memory("after discovery")

    # Only ids and emails are held for the whole loop. Loading every User row
    # up front kept every resume (tens of KB each) in memory until the batch
    # ended; each person is now loaded when their turn comes and released after.
    user_rows = db.query(models.User.id, models.User.email).filter(models.User.resume_text.isnot(None)).all()
    per_user_results = {}
    peak_rss = 0
    for user_id, email in user_rows:
        user = db.get(models.User, user_id)
        if user is None or not user.resume_text or not user.resume_text.strip():
            continue
        has_active_profile = db.query(models.SearchProfile).filter_by(
            user_id=user_id, active=True
        ).first()
        if not has_active_profile and not search_terms.implicit_profile(user.resume_text, user.location):
            db.expire_all()
            continue

        try:
            result = run_matching_for_user(db, user, max_jobs=settings.scheduled_run_max_jobs_per_user)
            per_user_results[email] = {
                "queued": len(result["queued_application_ids"]),
                "usage_limit_reached": result["usage_limit_reached"],
            }
        except Exception as e:
            # One user's failure (e.g. a transient DB issue mid-loop)
            # shouldn't stop the rest of the batch from running.
            db.rollback()
            per_user_results[email] = {"error": str(e)}
        # Let go of everything this person's run pulled into the session (jobs,
        # applications, tailored resumes) before the next person starts: the
        # session only holds loaded rows weakly, so once nothing else refers
        # to them they can be freed.
        user = result = None
        db.expire_all()
        gc.collect()
        mem = _log_memory(f"after user {user_id}")
        peak_rss = max(peak_rss, mem.get("rss", 0))

    return {
        "discovery": discovery_result,
        "users_processed": len(per_user_results),
        "memory_mb": _memory_mb(),
        "results": per_user_results,
    }


def run_scheduled_matching_background(run_log_id: int) -> None:
    """BackgroundTasks entry point for POST /internal/scheduled-run.

    Opens its own DB session rather than reusing the request's --
    FastAPI's Depends(get_db) session is closed as soon as the request
    context ends, which happens right after the response is sent (i.e.
    almost immediately, since the whole point of this function is to
    keep running after that). Using a closed session here would raise
    on the first query.

    Every exception is caught here on purpose: this runs with no HTTP
    client waiting on the other end to receive an error response, so an
    uncaught exception would just vanish into the server logs with the
    ScheduledRunLog row stuck at status="running" forever. Catching and
    recording it is what lets the external poller (and a human checking
    later) tell 'still running', 'failed', and 'genuinely done' apart.
    """
    import json as _json
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is None:
            return  # shouldn't happen; nothing sensible to update

        result = run_scheduled_matching_batch(db)

        log.status = "success"
        log.result_json = _json.dumps(result)
        log.finished_at = datetime.utcnow()
        db.commit()
    except Exception as e:
        db.rollback()
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is not None:
            log.status = "failed"
            log.error = str(e)
            log.finished_at = datetime.utcnow()
            db.commit()
    finally:
        db.close()


def run_discovery_background(run_log_id: int) -> None:
    """BackgroundTasks entry point for POST /pipeline/discover.

    Same pattern and same reasoning as run_scheduled_matching_background
    below (opens its own DB session rather than reusing the request's,
    since that session closes as soon as the response is sent -- which
    happens almost immediately once this task is merely QUEUED, not
    once it's actually done). Needed here for a very concrete reason:
    run_discovery makes dozens of sequential external HTTP calls
    (Greenhouse per-company, Lever, RSS, RemoteOK, Arbeitnow, Adzuna,
    USAJobs) -- calling it synchronously from the interactive "Find new
    matches" button held a single request open long enough to exceed
    the platform's timeout, producing a 502 that the browser reported
    as a CORS failure (Render's own timeout page doesn't carry the CORS
    headers FastAPI's middleware would have added to an actual
    response -- the CORS error was a symptom, not the real bug)."""
    import json as _json
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is None:
            return  # shouldn't happen; nothing sensible to update

        _log_memory("discovery start")
        result = run_discovery(db)
        _log_memory("discovery done")

        log.status = "success"
        log.result_json = _json.dumps(result)
        log.finished_at = datetime.utcnow()
        db.commit()
    except Exception as e:
        db.rollback()
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is not None:
            log.status = "failed"
            log.error = str(e)
            log.finished_at = datetime.utcnow()
            db.commit()
    finally:
        db.close()


def run_single_user_matching_background(run_log_id: int, user_id: int) -> None:
    """BackgroundTasks entry point for POST /pipeline/match.

    Same background+poll shape as run_discovery_background above, for
    the identical underlying reason (see ScheduledRunLog's own
    docstring, which already documents this exact failure mode for
    discovery): run_matching_for_user scores every unseen job with a
    real, sequential Claude API call, one at a time, with no way to
    parallelize that without changing what gets scored first -- see
    that function's own docstring. This endpoint used to call it
    inline, synchronously, in the request handler. For most runs
    (the free/pro tier per-click cap) that stayed under the platform's
    request timeout. It did NOT stay under it for a "welcome search"
    specifically (settings.welcome_search_job_cap, deliberately deeper
    than either tier's normal per-click cap, for a brand-new account's
    very first search ever) -- up to 100 sequential Claude calls,
    comfortably long enough to 502 before the response could ever be
    sent, which the browser reports as a CORS failure since Render's
    own timeout page doesn't carry the CORS headers FastAPI's
    middleware would have added to a real response. A real individual
    account hits its own welcome search exactly once, ever, so this
    stayed rare in practice -- until "Preview as individual" (see
    frontend/lib/previewMode.ts) let an admin account reach that same
    "first search ever" flow, turning a rare edge case into a
    routinely-hit one."""
    import json as _json
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is None:
            return  # shouldn't happen; nothing sensible to update

        user = db.get(models.User, user_id)
        if user is None:
            log.status = "failed"
            log.error = "User no longer exists."
            log.finished_at = datetime.utcnow()
            db.commit()
            return

        # Same tier/welcome-search cap logic the router used to apply
        # inline before this call -- moved here since the router no
        # longer computes it itself (see POST /pipeline/match).
        is_welcome_search = not user.used_welcome_search
        if is_welcome_search:
            max_jobs = settings.welcome_search_job_cap
        else:
            max_jobs = settings.pro_tier_match_run_job_cap if usage.is_pro(user) else settings.free_tier_match_run_job_cap

        _log_memory(f"match start (user {user_id})")
        result = run_matching_for_user(db, user, max_jobs=max_jobs, skip_usage_metering=is_welcome_search)
        _log_memory(f"match done (user {user_id})")

        if is_welcome_search:
            user.used_welcome_search = True
            db.commit()

        log.status = "success"
        log.result_json = _json.dumps({
            "queued_application_ids": result["queued_application_ids"],
            "usage_limit_reached": result["usage_limit_reached"],
            "near_misses": result["near_misses"],
            "hit_job_cap": result["hit_job_cap"],
            "off_target": result.get("off_target", 0),
            "is_welcome_search": is_welcome_search,
            "jobs_searched": max_jobs,
        })
        log.finished_at = datetime.utcnow()
        db.commit()
    except Exception as e:
        db.rollback()
        log = db.get(models.ScheduledRunLog, run_log_id)
        if log is not None:
            log.status = "failed"
            log.error = str(e)
            log.finished_at = datetime.utcnow()
            db.commit()
    finally:
        db.close()


def _parse_posted(value):
    """A source's raw posting date (unix seconds, ISO text, or nothing)
    -> naive UTC datetime, or None. Never raises: a source changing its
    date format must not break discovery."""
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
            return datetime.utcfromtimestamp(int(value))
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            from datetime import timezone
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except (ValueError, OverflowError, OSError):
        return None


PRIVATE_JOB_SOURCES = ("manual", "imported")


def _open_job_filters():
    """SQL conditions for 'worth showing': not marked closed, and not
    older than settings.job_max_age_days (by the source's own posted
    date if it gave one, else when discovery last saw it, else when we
    first found it). NULL is_active counts as active so rows from before
    the column existed keep working."""
    conds = [or_(models.Job.is_active.is_(None), models.Job.is_active.is_(True)),
             # Jobs a person typed in or pasted belong to that person only;
             # they must never be matched to anyone else.
             models.Job.source.notin_(PRIVATE_JOB_SOURCES),
             # A stated closing date that has passed (a day of grace for
             # dates that carry no time of day).
             or_(models.Job.closes_at.is_(None), models.Job.closes_at >= datetime.utcnow() - timedelta(days=1))]
    if settings.job_max_age_days and settings.job_max_age_days > 0:
        cutoff = datetime.utcnow() - timedelta(days=settings.job_max_age_days)
        conds.append(func.coalesce(models.Job.posted_at, models.Job.last_seen_at, models.Job.discovered_at) >= cutoff)
    return conds


def run_discovery(db: Session) -> dict:
    """Pulls fresh postings into the shared job pool.

    Writes and commits each source's postings as soon as that source
    finishes fetching, rather than accumulating every source's raw
    results into one big list and writing everything at the very end.
    The previous all-at-once approach held full job data (including
    complete descriptions) from all 8 sources -- Greenhouse across
    every configured company, Lever, RSS, RemoteOK, Arbeitnow, Adzuna
    keyword search, USAJobs, and Adzuna location-paired search -- in
    memory simultaneously for the whole run, which is a real, standing
    memory cost on every single discovery run (interactive or
    scheduled) that neither the scheduled-batch job cap nor the
    discovery-overlap guard touches -- both of those address different
    problems (unbounded per-user matching work, and multiple discovery
    passes stacking concurrently), not this. Writing incrementally
    means peak memory during discovery is bounded by whichever single
    source returns the most postings, not the sum of all 8 -- each
    source's raw list is eligible for garbage collection as soon as
    it's written, instead of staying alive until the very end of the
    function.

    Uses a database-level INSERT ... ON CONFLICT DO NOTHING rather than
    a manual "check if it exists, then insert" loop. The manual version
    had a real gap: it only committed once at the end of the whole
    loop, so two jobs with the same (source, external_id) landing in
    the same batch -- or two near-simultaneous requests racing each
    other, since this runs in a thread pool -- could both pass the
    "does this exist" check before either had committed, then crash
    into each other's INSERT with a UniqueViolation. Postgres and
    SQLite both resolve ON CONFLICT atomically at the database level,
    which closes that gap regardless of the exact interleaving.
    """
    insert_fn = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert

    def _write_and_commit(jobs: list[dict]) -> int:
        """Inserts one source's jobs and commits immediately, so that
        source's raw data (this function's own `jobs` list, and
        whatever the caller held before passing it in) can be freed
        right away rather than living until run_discovery returns."""
        new_count = 0
        for j in jobs:
            stmt = insert_fn(models.Job).values(
                source=j["source"], external_id=j["external_id"], company=j["company"],
                title=j["title"], location=j["location"], url=j["url"],
                description=j["description"],
                # .get() rather than direct indexing -- only the Adzuna
                # source populates these (see adzuna.py); Greenhouse/Lever/
                # RSS job dicts simply don't have these keys at all, and
                # should insert with "no salary data" rather than a KeyError.
                salary_min=j.get("salary_min"), salary_max=j.get("salary_max"),
                salary_currency=j.get("salary_currency", ""),
                salary_is_predicted=j.get("salary_is_predicted", False),
                last_seen_at=run_started, posted_at=_parse_posted(j.get("posted")),
                closes_at=_parse_posted(j.get("closes")),
                is_active=True,
            ).on_conflict_do_nothing(index_elements=["source", "external_id"])
            result = db.execute(stmt)
            if result.rowcount > 0:
                new_count += 1
        db.commit()
        _mark_seen(jobs)
        return new_count

    def _mark_seen(jobs: list[dict]) -> None:
        """Postings that were already in the pool: record that the source
        still lists them (and re-open one that had been marked closed)."""
        by_source: dict[str, list[str]] = {}
        for j in jobs:
            by_source.setdefault(j["source"], []).append(j["external_id"])
        for source, ids in by_source.items():
            for i in range(0, len(ids), 500):
                db.query(models.Job).filter(
                    models.Job.source == source,
                    models.Job.external_id.in_(ids[i:i + 500]),
                ).update({models.Job.last_seen_at: run_started, models.Job.is_active: True},
                         synchronize_session=False)
        for j in jobs:
            closes = _parse_posted(j.get("closes"))
            if closes:
                db.query(models.Job).filter(
                    models.Job.source == j["source"], models.Job.external_id == j["external_id"],
                ).update({models.Job.closes_at: closes}, synchronize_session=False)
        db.commit()

    def _close_unlisted(source: str, jobs: list[dict]) -> int:
        """Greenhouse and Lever return EVERY open role for a company, so a
        role we stored earlier that is missing from a successful fetch has
        been closed or filled. Only companies that returned at least one
        posting this run are touched, so a failed or empty fetch can never
        wipe a company's jobs."""
        companies = {j["company"] for j in jobs if j.get("company")}
        if not companies:
            return 0
        closed = db.query(models.Job).filter(
            models.Job.source == source,
            models.Job.company.in_(companies),
            or_(models.Job.last_seen_at.is_(None), models.Job.last_seen_at < run_started),
            or_(models.Job.is_active.is_(None), models.Job.is_active.is_(True)),
        ).update({models.Job.is_active: False}, synchronize_session=False)
        db.commit()
        return closed

    total_discovered = 0
    total_new = 0
    run_started = datetime.utcnow()
    source_stats: list[dict] = []

    def _record(name: str, fetched: int, new: int, detail: str = "") -> None:
        """One line per source for the Admin health page: what it returned and,
        when it returned nothing, why (switched off, blocked, or just empty)."""
        notes, switched_off = source_report.take(name)
        # A source's postings are written and dropped by now: hand their memory
        # back before the next source loads its own.
        from app.services import memory_guard
        memory_guard.trim()
        if fetched > 0:
            status = "ok"
        elif switched_off:
            status = "not_configured"
        elif notes:
            status = "failed"
        else:
            status = "empty"
        source_stats.append({"name": name, "status": status, "fetched": fetched, "new": new,
                             "notes": notes, "detail": detail})

    gh_jobs = greenhouse.fetch_all(discovery_sources.GREENHOUSE_COMPANIES)
    total_discovered += len(gh_jobs)
    _n = _write_and_commit(gh_jobs)
    total_new += _n
    _record("greenhouse", len(gh_jobs), _n)
    gh_closed = _close_unlisted("greenhouse", gh_jobs)
    print(f"[discovery] greenhouse: {len(gh_jobs)} raw postings, written and committed; {gh_closed} no longer listed (closed)")
    del gh_jobs

    lever_jobs = lever.fetch_all(discovery_sources.LEVER_COMPANIES)
    total_discovered += len(lever_jobs)
    _n = _write_and_commit(lever_jobs)
    total_new += _n
    _record("lever", len(lever_jobs), _n)
    lever_closed = _close_unlisted("lever", lever_jobs)
    print(f"[discovery] lever: {len(lever_jobs)} raw postings, written and committed; {lever_closed} no longer listed (closed)")
    del lever_jobs

    rss_jobs = rss_boards.fetch_all(discovery_sources.RSS_JOB_FEEDS)
    total_discovered += len(rss_jobs)
    _n = _write_and_commit(rss_jobs)
    total_new += _n
    _record("rss", len(rss_jobs), _n)
    print(f"[discovery] rss: {len(rss_jobs)} raw postings, written and committed")
    del rss_jobs

    # RemoteOK: free, no-auth, general-purpose public JSON API -- despite
    # the name recognition being programming-heavy, lists roles across
    # many functions (design, support, sales, marketing, PM, etc), so
    # this is a genuine additional job bank rather than a niche source.
    # See remoteok.py's module docstring for the important caveat that
    # its exact field shape couldn't be verified with a live fetch from
    # the build environment -- its diagnostic logging is deliberately
    # thorough for exactly that reason.
    remoteok_jobs = remoteok.fetch_jobs()
    total_discovered += len(remoteok_jobs)
    _n = _write_and_commit(remoteok_jobs)
    total_new += _n
    _record("remoteok", len(remoteok_jobs), _n)
    print(f"[discovery] remoteok: {len(remoteok_jobs)} raw postings, written and committed")
    del remoteok_jobs

    # Arbeitnow: free, no-auth, general-purpose public JSON API pulling
    # from real ATS platforms -- primarily Europe-based, but includes
    # remote postings the existing location matcher already knows how
    # to surface for a Remote-seeking profile regardless of employer
    # country. See arbeitnow.py's module docstring for the same
    # unverified-live-schema caveat remoteok.py has.
    arbeitnow_jobs = arbeitnow.fetch_jobs()
    total_discovered += len(arbeitnow_jobs)
    _n = _write_and_commit(arbeitnow_jobs)
    total_new += _n
    _record("arbeitnow", len(arbeitnow_jobs), _n)
    print(f"[discovery] arbeitnow: {len(arbeitnow_jobs)} raw postings, written and committed")
    del arbeitnow_jobs

    # Adzuna: general, all-industries keyword search -- driven by
    # whatever titles are actually in people's active search profiles
    # right now, not a fixed list. See _collect_active_search_titles()
    # and _select_keyword_rotation() above for why. No-ops cleanly if
    # ADZUNA_APP_ID/ADZUNA_APP_KEY aren't configured (see adzuna.py).
    search_titles = _collect_active_search_titles(db)
    keywords_this_run = _select_keyword_rotation(search_titles, settings.adzuna_max_keywords_per_run)
    print(f"[discovery] {len(search_titles)} distinct active search-profile title(s) total, "
          f"{len(keywords_this_run)} selected for Adzuna this run")
    adzuna_jobs = adzuna.fetch_by_keywords(keywords_this_run)
    total_discovered += len(adzuna_jobs)
    _n = _write_and_commit(adzuna_jobs)
    total_new += _n
    _record("adzuna", len(adzuna_jobs), _n, f"{len(keywords_this_run)} job title(s) searched")
    print(f"[discovery] adzuna (keyword): {len(adzuna_jobs)} raw postings, written and committed")
    del adzuna_jobs

    # USAJobs: US federal job search, keyword-driven off the same
    # search_titles collected above -- reuses _select_keyword_rotation()
    # with its own independent cap/rotation state (usajobs_max_keywords_
    # per_run) rather than sharing Adzuna's exact selected keyword set,
    # since the two sources have entirely separate rate limits and there's
    # no reason a run should be limited to the SAME 15 titles for both.
    # No-ops cleanly if USAJOBS_API_KEY/USAJOBS_EMAIL aren't configured
    # (see usajobs.py).
    usajobs_keywords_this_run = _select_keyword_rotation(search_titles, settings.usajobs_max_keywords_per_run)
    print(f"[discovery] {len(usajobs_keywords_this_run)} selected for USAJobs this run")
    usajobs_jobs = usajobs.fetch_by_keywords(usajobs_keywords_this_run)
    total_discovered += len(usajobs_jobs)
    _n = _write_and_commit(usajobs_jobs)
    total_new += _n
    _record("usajobs", len(usajobs_jobs), _n, f"{len(usajobs_keywords_this_run)} job title(s) searched")
    print(f"[discovery] usajobs: {len(usajobs_jobs)} raw postings, written and committed")
    del usajobs_jobs

    # Location-paired queries: additive to the broad keyword-only batch
    # above, not a replacement. A purely national "what=Compliance
    # Analyst" search can under-serve a profile targeting one specific
    # city -- pairing keywords with real place names via Adzuna's
    # `where` filter directly boosts how much of what gets discovered
    # actually fits a narrow-location profile, rather than relying on
    # the broad search to happen to surface enough local results on its
    # own. Location hints exclude "Remote" (see
    # _collect_active_location_hints()'s docstring for why) -- broad
    # queries already cover remote postings fine regardless of `where`.
    location_hints = _collect_active_location_hints(db)
    location_pairs_this_run = []
    if location_hints and keywords_this_run:
        max_pairs = settings.adzuna_max_location_pairs_per_run
        for i in range(min(max_pairs, len(keywords_this_run))):
            kw = keywords_this_run[i]
            loc = location_hints[i % len(location_hints)]  # round-robin through available locations
            location_pairs_this_run.append((kw, loc))
    print(f"[discovery] {len(location_hints)} distinct active search-profile location hint(s) total, "
          f"{len(location_pairs_this_run)} keyword/location pair(s) selected for Adzuna this run")
    adzuna_location_jobs = adzuna.fetch_by_keyword_location_pairs(location_pairs_this_run)
    total_discovered += len(adzuna_location_jobs)
    _n = _write_and_commit(adzuna_location_jobs)
    total_new += _n
    _record("adzuna_location", len(adzuna_location_jobs), _n, f"{len(location_pairs_this_run)} title + place pair(s) searched")
    print(f"[discovery] adzuna (location-paired): {len(adzuna_location_jobs)} raw postings, written and committed")
    del adzuna_location_jobs

    # Web-wide search (JSearch / Jooble): the same titles and places people
    # put in their search profiles, sent to search engines that cover
    # LinkedIn, Indeed, Glassdoor and company career pages. Each does
    # nothing until its key is set.
    def _title_place_pairs(limit: int) -> list[tuple[str, str]]:
        titles = _select_keyword_rotation(search_titles, limit)
        return [(t, location_hints[i % len(location_hints)] if location_hints else "") for i, t in enumerate(titles)]

    for _name, _mod, _cap in (("jsearch", jsearch, settings.jsearch_max_queries_per_run),
                              ("jooble", jooble, settings.jooble_max_queries_per_run)):
        _pairs = _title_place_pairs(_cap)
        _jobs = _mod.fetch_by_queries(_pairs)
        total_discovered += len(_jobs)
        _n = _write_and_commit(_jobs)
        total_new += _n
        _record(_name, len(_jobs), _n, f"{len(_pairs)} search(es) sent")
        print(f"[discovery] {_name}: {len(_jobs)} raw postings, written and committed")
        del _jobs

    print(f"[discovery] total this run -- discovered: {total_discovered}, new: {total_new}")
    closed_apps = close_applications_for_closed_jobs(db)
    if closed_apps:
        print(f"[discovery] {closed_apps} waiting application(s) closed because their posting is gone")
    return {"discovered": total_discovered, "new": total_new, "sources": source_stats}


def _job_is_closed_expr():
    return or_(
        models.Job.is_active.is_(False),
        and_(models.Job.closes_at.isnot(None), models.Job.closes_at < datetime.utcnow() - timedelta(days=1)),
    )


def close_applications_for_closed_jobs(db: Session) -> int:
    """Applications still waiting on the person (awaiting review, or
    approved but not yet sent) whose posting has since closed become
    "closed", so nobody is asked to apply to a job that is gone. Anything
    already submitted or further along is never touched."""
    ids = [i for (i,) in db.query(models.Job.id).filter(_job_is_closed_expr()).all()]
    if not ids:
        return 0
    now = datetime.utcnow()
    count = 0
    for i in range(0, len(ids), 500):
        count += db.query(models.Application).filter(
            models.Application.job_id.in_(ids[i:i + 500]),
            models.Application.status.in_(("pending_approval", "approved")),
        ).update({
            models.Application.status: "closed",
            models.Application.status_updated_at: now,
            models.Application.notes: "This posting has closed, so there is nothing left to apply to.",
        }, synchronize_session=False)
    db.commit()
    return count


def recheck_pending_postings(db: Session, limit: int | None = None) -> dict:
    """Opens the page of jobs people are still sitting on (awaiting review
    or approved) to see if they closed since they were matched. Each job is
    looked at at most once every settings.pending_recheck_days, oldest
    check first, and at most `limit` per run, so the cost stays flat as the
    list grows."""
    if not settings.verify_posting_live:
        return {"checked": 0, "closed": 0, "applications_closed": 0}
    limit = settings.pending_recheck_per_run if limit is None else limit
    stale_before = datetime.utcnow() - timedelta(days=settings.pending_recheck_days)
    if limit <= 0:
        return {"checked": 0, "closed": 0, "applications_closed": close_applications_for_closed_jobs(db)}
    rows = db.query(models.Job).join(models.Application, models.Application.job_id == models.Job.id).filter(
        models.Application.status.in_(("pending_approval", "approved")),
        or_(models.Job.is_active.is_(None), models.Job.is_active.is_(True)),
        or_(models.Job.live_checked_at.is_(None), models.Job.live_checked_at < stale_before),
        models.Job.url != "",
    ).order_by(models.Job.live_checked_at.asc().nullsfirst()).distinct().limit(limit).all()

    jobs = {j.id: j.url for j in rows}
    from concurrent.futures import ThreadPoolExecutor
    workers = max(1, min(settings.matching_concurrency, len(jobs) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        verdicts = dict(zip(jobs.keys(), pool.map(posting_check.check_posting, jobs.values())))

    now = datetime.utcnow()
    closed = 0
    for job in rows:
        verdict = verdicts.get(job.id)
        if verdict is not None:
            job.live_checked_at = now
        if verdict is False:
            job.is_active = False
            closed += 1
    db.commit()
    return {"checked": len(rows), "closed": closed, "applications_closed": close_applications_for_closed_jobs(db)}


def _all_profiles_exclude_company(profiles: list[dict], company: str) -> bool:
    """True only if EVERY active profile explicitly excludes this
    company -- used to decide whether a job with profile_name=None
    should be marked ScoredJob permanently (see its use above). A job
    skipped by some profiles on company and others on location is
    treated as recoverable (returns False here) rather than durable --
    the safe default, since the only cost of under-marking is one
    wasted (cheap, no-LLM-call) iteration on a future run, while
    over-marking permanently hides a job that a profile edit should
    have been able to surface again.
    """
    company_lower = (company or "").lower()
    active = [p for p in profiles if p.get("active", True)]
    if not active:
        return False
    return all(company_lower in {c.lower() for c in p.get("exclude_companies", [])} for p in active)


def run_matching_for_user(db: Session, user: models.User, max_jobs: int | None = None, skip_usage_metering: bool = False) -> dict:
    """Returns {"queued_application_ids": [...], "usage_limit_reached": bool,
    "skipped_reason": str | None}. Never raises for expected "nothing to
    do" cases (no resume, no active profiles) -- those come back as a
    skipped_reason instead, since a batch job processing many users needs
    to move on to the next one rather than crash the whole run.

    max_jobs bounds how many unseen jobs get scored in this single call.
    Every job scores via a real Claude API call, sequentially -- with no
    cap, one click of the "Find new matches" button could mean hundreds
    of sequential API calls in a single blocking HTTP request (everything
    up to the user's monthly limit, which for an admin account is
    unbounded), taking minutes with no way for the UI to show real
    progress in between. The interactive endpoint (POST /pipeline/match)
    passes a tier-based cap so a click returns in a reasonable time; the
    scheduled batch job (POST /internal/scheduled-run) passes none, so it
    still works through the full backlog overnight. hit_job_cap in the
    return value tells the caller there's more left uncapped by usage --
    worth surfacing differently from "genuinely out of jobs to score."

    skip_usage_metering=True bypasses usage.check_and_increment entirely
    for this call -- used for the one-time "welcome search" (see
    models.User.used_welcome_search) so a brand-new user's first search
    doesn't eat into their monthly match quota before they've even seen
    what the product can find. hit_job_cap (from max_jobs truncation) is
    unrelated and still works normally either way -- that just reflects
    whether more unseen jobs exist beyond what got scored this run, which
    is useful information regardless of billing.
    """
    if not user.resume_text.strip():
        return {"queued_application_ids": [], "usage_limit_reached": False, "skipped_reason": "no_resume", "near_misses": [], "hit_job_cap": False}

    profiles_rows = db.query(models.SearchProfile).filter_by(user_id=user.id, active=True).all()
    implicit = None
    if not profiles_rows:
        # No search profile yet: search by the job titles on their default resume.
        implicit = search_terms.implicit_profile(user.resume_text, user.location)
        if implicit is None:
            return {"queued_application_ids": [], "usage_limit_reached": False, "skipped_reason": "no_active_profiles", "near_misses": [], "hit_job_cap": False}

    profiles = [implicit] if implicit else [{
        "name": p.name,
        "titles": json.loads(p.titles),
        "locations": json.loads(p.locations),
        "seniority": json.loads(p.seniority),
        "min_match_score": p.min_match_score,
        "exclude_companies": json.loads(p.exclude_companies),
        "keywords_required": json.loads(p.keywords_required),
        "keywords_excluded": json.loads(p.keywords_excluded),
        "active": p.active,
        "radius_miles": p.radius_miles,
    } for p in profiles_rows]

    # What the person has told us by rejecting matches (and why) rides along
    # as a soft signal; empty until there is enough of it to mean something.
    feedback_notes = match_feedback.notes_for(db, user.id)
    if feedback_notes:
        for prof in profiles:
            prof["feedback_notes"] = feedback_notes

    already_applied_subq = db.query(models.Application.job_id).filter(
        models.Application.user_id == user.id
    ).subquery()
    already_scored_subq = db.query(models.ScoredJob.job_id).filter(
        models.ScoredJob.user_id == user.id
    ).subquery()
    # ORDER BY discovered_at DESC is load-bearing, not cosmetic: without
    # it, this query returns rows in whatever order Postgres feels like
    # (effectively insertion/id order in practice), and greenhouse.py's
    # ~2,800-job backlog -- inserted every run BEFORE adzuna.py's much
    # smaller, keyword-driven results -- permanently sits at the front
    # of that order. A capped run (max_jobs=25 on the interactive
    # "Find new matches" button) would then need on the order of a
    # hundred clicks before ever reaching a single Adzuna row, no
    # matter how many fresh, well-targeted postings Adzuna just found.
    # Newest-first means a click always sees this run's freshest finds
    # (across every source) before working backward into the old
    # backlog -- the nightly scheduled job (max_jobs=None) still clears
    # the full backlog regardless of order, so nothing is lost, just
    # reprioritized for the interactive, capped case.
    # Deliberately a LIGHTWEIGHT query -- only id/title, not full Job
    # objects (which include the full posting description, often
    # several KB each). This is a real, confirmed production memory
    # problem: Render's "ran out of memory (used over 512MB)" restarts
    # correlated directly with matching runs, and this query is why --
    # the old version below loaded the ENTIRE shared unseen-job
    # backlog (every source combined, ~2,800+ from Greenhouse alone
    # per the comment above) as full ORM objects with complete
    # descriptions, just to sort/filter it down to a `max_jobs` cap of
    # 25-100 on an ordinary interactive click. That backlog only grows
    # over time as discovery keeps running, so the memory spike on
    # every single "Find new matches" click got worse the longer this
    # service has been live -- consistent with the OOM restarts
    # clustering later in the day rather than right after a deploy.
    #   unseen_jobs = db.query(models.Job).filter(...).order_by(...).all()
    # Now: pick which job ids are in scope using only id+title (cheap),
    # THEN fetch full Job rows for just those ids below -- so peak
    # memory for a capped run is bounded by max_jobs full postings,
    # not the whole backlog.
    unseen_rows = db.query(
        models.Job.id, models.Job.title, models.Job.location, models.Job.company,
        # Only the start of the description, for the relevance check below
        # (the full text is fetched later for the few jobs actually scored).
        func.substr(models.Job.description, 1, 800).label("snippet"),
    ).filter(
        not_(models.Job.id.in_(already_applied_subq)),
        not_(models.Job.id.in_(already_scored_subq)),
        *_open_job_filters(),
    ).order_by(models.Job.discovered_at.desc()).all()

    # Free check before any paid scoring: skip postings whose title is
    # nowhere near what any profile wants (or contains a word the person
    # excluded). These are not marked as scored, so editing a profile
    # brings them back into play.
    before_gate = len(unseen_rows)
    if settings.match_relevance_check:
        unseen_rows = [r for r in unseen_rows if search_terms.title_fits(r.title, profiles, r.snippet or "")]
    off_target = before_gate - len(unseen_rows)

    # Free check on where the job is, BEFORE the budget cap below. Jobs that are
    # nowhere near any profile's places used to be picked first (newest first),
    # burn the whole cap and the person's match quota, and leave the real
    # candidates unreached. They stay unscored, so editing a profile's places
    # brings them back.
    if not settings.match_location_fallback:
        unseen_rows = [
            r for r in unseen_rows
            if any(matcher._location_matches(p.get("locations", []), r.location or "", r.title or "", p.get("radius_miles"))
                   for p in profiles)
        ]

    # One opening, one card: the same company and title posted in several towns
    # (or on several boards) is a single job. Skip any the person already has
    # or has already been shown, and keep only the first of a group here. The
    # first is the one nearest to what they searched, since the location check
    # above has already run. Skipped repeats are marked seen so they never come back.
    seen_keys = {
        search_terms.dupe_key(c, t)
        for c, t in db.query(models.Job.company, models.Job.title).distinct()
        .join(models.Application, models.Application.job_id == models.Job.id)
        .filter(models.Application.user_id == user.id).all()
    }
    seen_keys |= {
        search_terms.dupe_key(c, t)
        for c, t in db.query(models.Job.company, models.Job.title).distinct()
        .join(models.ScoredJob, models.ScoredJob.job_id == models.Job.id)
        .filter(models.ScoredJob.user_id == user.id).all()
    }
    kept_rows, repeat_ids = [], []
    for r in unseen_rows:
        k = search_terms.dupe_key(r.company, r.title)
        if k in seen_keys:
            repeat_ids.append(r.id)
        else:
            seen_keys.add(k)
            kept_rows.append(r)
    if repeat_ids:
        insert_fn = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
        for jid in repeat_ids:
            db.execute(insert_fn(models.ScoredJob).values(user_id=user.id, job_id=jid)
                       .on_conflict_do_nothing(index_elements=["user_id", "job_id"]))
        db.commit()
    unseen_rows = kept_rows

    hit_job_cap = False
    if max_jobs is not None and len(unseen_rows) > max_jobs:
        hit_job_cap = True
        # Prioritize jobs whose title has some keyword overlap with what
        # any active profile is actually looking for, before falling
        # back to pure recency for the rest of the capped budget.
        # Without this, a capped interactive search could burn its
        # entire budget scoring jobs from a completely unrelated
        # category just because they happen to be the most recently
        # discovered postings in the whole shared, cross-industry job
        # pool -- the LLM (score_job/best_profile_match, called below)
        # still does the actual relevance judgment; this only changes
        # which jobs get a CHANCE to be scored when the budget can't
        # cover every unseen job. The uncapped nightly batch
        # (max_jobs=None) doesn't need this -- it works through every
        # unseen job eventually regardless of order.
        keyword_terms = set()
        for p in profiles:
            for term in p["titles"] + p["keywords_required"]:
                keyword_terms.update(w for w in re.split(r"[\s\-/]+", term.lower()) if len(w) >= 2)

        if keyword_terms:
            def _title_is_relevant(row) -> bool:
                title_words = set(re.split(r"[\s\-/]+", row.title.lower()))
                return not title_words.isdisjoint(keyword_terms)

            relevant = [r for r in unseen_rows if _title_is_relevant(r)]
            rest = [r for r in unseen_rows if not _title_is_relevant(r)]
            unseen_rows = relevant + rest  # each half keeps its original recency order

        unseen_rows = unseen_rows[:max_jobs]

    # Fetch full Job rows (description, salary, etc.) only for the ids
    # actually selected above -- for the common capped/interactive
    # case this is `max_jobs` rows, not the whole backlog. .in_() does
    # not preserve order, so re-sort to match the order already
    # decided (recency, or recency-within-relevance-bucket) by
    # unseen_rows.
    selected_ids = [r.id for r in unseen_rows]
    jobs_by_id = {j.id: j for j in db.query(models.Job).filter(models.Job.id.in_(selected_ids)).all()}
    unseen_jobs = [jobs_by_id[i] for i in selected_ids if i in jobs_by_id]

    queued = []
    near_miss_candidates = []  # (score, {title, company, url, score, reason, matched_profile})
    NEAR_MISS_CAP = 6
    NEAR_MISS_GAP = 20
    limit_hit = False

    # Three phases instead of one job-at-a-time loop, because scoring is
    # network-bound (one Claude call per job per profile) and doing it
    # strictly sequentially made a 100-job search take ~20 minutes:
    #   1. meter usage, in the original order, stopping at the limit
    #   2. score the metered jobs a few at a time (no DB access in the
    #      worker threads -- only the main thread ever touches `db`)
    #   3. walk the results in the ORIGINAL order doing the same DB
    #      writes, tailoring and notifications as before
    # Job dicts are built up front, before any commit can expire the ORM
    # rows, so worker threads only ever read plain dicts.
    def _job_dict(job_row) -> dict:
        return {
            "title": job_row.title, "company": job_row.company,
            "location": job_row.location, "url": job_row.url,
            "description": job_row.description,
            "salary_min": job_row.salary_min, "salary_max": job_row.salary_max,
            "salary_currency": job_row.salary_currency, "salary_is_predicted": job_row.salary_is_predicted,
        }

    job_dicts = {job_row.id: _job_dict(job_row) for job_row in unseen_jobs}
    resume_text = user.resume_text

    # Free check on the resume: a posting that shares almost none of its key
    # terms with the resume is a different field. Mark it seen (no AI call, no
    # quota used) so it does not take a slot in every future run.
    fit_skipped = [j.id for j in unseen_jobs if resume_fit.check(resume_text, j.description or "")["fits"] is False]
    if fit_skipped:
        insert_fn = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
        for jid in fit_skipped:
            db.execute(insert_fn(models.ScoredJob).values(user_id=user.id, job_id=jid)
                       .on_conflict_do_nothing(index_elements=["user_id", "job_id"]))
        db.commit()
        skip_set = set(fit_skipped)
        unseen_jobs = [j for j in unseen_jobs if j.id not in skip_set]

    to_score = []
    for job_row in unseen_jobs:
        if not skip_usage_metering:
            try:
                usage.check_and_increment(db, user, "match", 1)
            except HTTPException:
                limit_hit = True
                break
        to_score.append(job_row)

    def _score_one(job_row_id: int):
        try:
            best = matcher.best_profile_match(job_dicts[job_row_id], resume_text, profiles)
            # Only a job that is about to be shown to the person is worth a
            # network round-trip: confirm its posting is still open.
            # True/None keep it; False (clearly closed) drops it in phase 3.
            if settings.verify_posting_live and best and best.get("meets_threshold"):
                best["posting_live"] = posting_check.check_posting(job_dicts[job_row_id].get("url", ""))
            return best, None
        except Exception as e:  # reported + refunded in phase 3, on the main thread
            return None, e

    ids_to_score = [r.id for r in to_score]
    workers = max(1, min(settings.matching_concurrency, len(ids_to_score) or 1))
    if workers == 1:
        scored_results = [_score_one(i) for i in ids_to_score]
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as pool:
            scored_results = list(pool.map(_score_one, ids_to_score))  # keeps input order

    # Only the best few matches of a run get a full resume rewrite (a
    # Claude call + .docx each); the rest keep the base resume and can
    # be tailored on demand (POST /applications/{id}/retailor).
    tailor_job_ids = set()
    if settings.auto_tailor_top_n > 0:
        accepted = [
            (res[0]["score"], jid) for jid, res in zip(ids_to_score, scored_results)
            if res[0] is not None and res[0]["meets_threshold"] and res[0].get("posting_live") is not False
        ]
        accepted.sort(key=lambda t: t[0], reverse=True)
        tailor_job_ids = {jid for _, jid in accepted[:settings.auto_tailor_top_n]}

    for job_row, (best, score_error) in zip(to_score, scored_results):
        job = job_dicts[job_row.id]
        if score_error is not None:
            # This was previously silent -- caught, refunded, skipped,
            # with zero trace of *why*. That made a real failure (bad
            # API key, rate limit, model returning malformed JSON) look
            # identical in the logs to "nothing matched," which is
            # exactly the ambiguity that made this bug hard to diagnose
            # from the outside. Printed so it shows up in Render's log
            # stream without needing a new logging dependency.
            print(f"[matcher] scoring failed for job {job_row.id} ({job_row.company} — {job_row.title}): {score_error}")
            usage.decrement(db, user.id, "match", 1)
            continue

        # Mark this job as evaluated for this user regardless of scoring
        # outcome (a real LLM score, meeting threshold or not) -- EXCEPT
        # when profile_name is None purely because every active profile
        # hard-skipped it on LOCATION. That skip is comparatively likely
        # to change (a profile's locations get edited far more often
        # than exclude_companies does), and marking it scored here would
        # permanently hide it from ever being reconsidered -- including
        # from the location-fallback pass a few lines below, which
        # needs exactly these jobs to still be "unseen" when the
        # primary pass found nothing to show. A company-excluded job
        # (profile_name also None, but for that reason) still gets
        # marked -- that exclusion IS meant to be durable. ON CONFLICT
        # DO NOTHING guards the same race the discovery insert guards
        # against -- two near-simultaneous runs for the same user
        # shouldn't crash into each other's insert.
        if best["profile_name"] is not None or _all_profiles_exclude_company(profiles, job_row.company):
            insert_fn = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
            db.execute(
                insert_fn(models.ScoredJob)
                .values(user_id=user.id, job_id=job_row.id)
                .on_conflict_do_nothing(index_elements=["user_id", "job_id"])
            )
            db.commit()

        if not best["meets_threshold"]:
            # A None profile_name means best_profile_match hard-skipped
            # this job for EVERY active profile (wrong location, or an
            # excluded company) without ever calling the LLM -- it was
            # never actually evaluated, so showing it as a "closest
            # this run" near-miss would be misleading (it'd display
            # score: 0 and a generic explanation, looking like a real
            # but very poor match rather than a job that was correctly
            # ruled out before scoring even started).
            # Only a genuinely close call is worth showing: within NEAR_MISS_GAP of the
            # profile's bar. A 25% "closest match" is just noise.
            if best["profile_name"] is not None and best["score"] >= best.get("min_match_score", 70) - NEAR_MISS_GAP:
                # Track the closest-scoring misses as we go, capped at
                # NEAR_MISS_CAP, so a search that finds nothing real still
                # has something concrete to show -- "nothing hit your bar,
                # but here's what came closest" rather than a cold empty
                # state that looks like the tool didn't do anything.
                near_miss_candidates.append((best["score"], {
                    "job_id": job_row.id,
                    "title": job_row.title, "company": job_row.company, "url": job_row.url,
                    "score": best["score"], "reason": best["reason"],
                    "matched_profile": best["profile_name"],
                    "salary_min": job_row.salary_min, "salary_max": job_row.salary_max,
                    "salary_currency": job_row.salary_currency, "salary_is_predicted": job_row.salary_is_predicted,
                    "location_mismatch": False,
                    "found_at": datetime.utcnow().isoformat() + "Z",
                }))
                near_miss_candidates.sort(key=lambda t: t[0], reverse=True)
                near_miss_candidates = near_miss_candidates[:NEAR_MISS_CAP]
            continue

        if best.get("posting_live") is not None:
            job_row.live_checked_at = datetime.utcnow()
        if best.get("posting_live") is False:
            # The posting's own page says it's closed -- don't show it, and
            # take it out of the pool so nobody else is matched to it.
            print(f"[pipeline] skipping closed posting {job_row.id} ({job_row.company} — {job_row.title})")
            job_row.is_active = False
            db.commit()
            continue

        application = models.Application(
            user_id=user.id, job_id=job_row.id,
            matched_profile=best["profile_name"], match_score=best["score"],
            match_reason=best["reason"], status="pending_approval",
        )
        db.add(application)
        db.commit()
        db.refresh(application)

        resume_path = ""
        resume_bytes = None
        if job_row.id not in tailor_job_ids:
            # Outside this run's top matches: skip the (costly) automatic
            # rewrite. Nothing is lost -- "Re-tailor" on the application
            # does it on demand, and counts against the tailoring quota
            # only when actually used.
            application.notes = "Using your base resume — click Tailor resume to customize it for this job."
            db.commit()
        else:
            try:
                usage.check_and_increment(db, user, "tailor_resume", 1)
                job["matched_profile"] = best["profile_name"]
                job["match_score"] = best["score"]
                resume_path, resume_bytes, rationale = resume_customizer.customize_for_job(
                    user.id, user.resume_text, job, application.id, facts=resume_facts.for_prompt(db, user.id)
                )
                application.tailored_resume_path = resume_path
                application.tailored_resume_data = resume_bytes
                application.tailoring_rationale = rationale
                db.commit()
            except HTTPException:
                application.notes = "Resume not tailored — monthly tailoring limit reached; using base resume."
                db.commit()
            except Exception as e:
                print(f"[resume_customizer] tailoring failed for application {application.id}: {e}")
                usage.decrement(db, user.id, "tailor_resume", 1)
                application.notes = "Resume tailoring failed this run — using base resume. You can retry from the dashboard later."
                db.commit()

        notify_addr = user.notify_email or user.email
        preference = user.notification_preference or "every_match"
        channel = user.notification_channel or "email"
        clears_threshold = best["score"] >= (user.notification_min_score or 0)
        # "off" -> never notify. "daily_digest" -> never notify HERE; the
        # digest job (send_daily_digests, run once a day) picks up every
        # Application created since the user's last digest, so this
        # match still gets surfaced, just batched instead of immediate.
        # Applies the same way regardless of whether this run came from
        # a manual click or the scheduled job -- one preference, one
        # behavior, not a confusing split by trigger source.
        smart_instant = False
        if preference == "smart":
            from app.services import job_alerts
            sent_today = db.query(func.count(models.Application.id)).filter(
                models.Application.user_id == user.id,
                models.Application.alerted_at > datetime.utcnow() - timedelta(hours=24),
            ).scalar() or 0
            smart_instant = job_alerts.is_instant(best["score"], user, sent_today)
            if smart_instant:
                application.alerted_at = datetime.utcnow()
                db.commit()
        if (preference == "every_match" and clears_threshold) or smart_instant:
            job_notify = {**job, "matched_profile": best["profile_name"], "match_score": best["score"],
                          "match_reason": best["reason"]}
            if channel in ("email", "both"):
                try:
                    notifier.notify_new_match(notify_addr, job_notify, application.id, resume_path, resume_bytes)
                except Exception as e:
                    print(f"[pipeline] New match email failed for user {user.id}, application {application.id}: {e}")
            # sms_consent is enforced at the point channel gets set
            # (routers/me.py) -- checked again here as defense in depth,
            # not because it should ever be false while channel includes
            # sms, but a stale/directly-edited row shouldn't be able to
            # bypass consent just because this check was skipped.
            if channel in ("sms", "both") and user.sms_consent:
                try:
                    sms.notify_new_match_sms(user.phone, job_notify)
                except Exception as e:
                    print(f"[pipeline] New match SMS failed for user {user.id}, application {application.id}: {e}")
            # Discord is an additive channel (opt-in via its own
            # matches_enabled toggle), governed by the same preference and
            # score floor as email/SMS above.
            try:
                discord_notify.notify_new_match(db, user, {**job_notify, "url": job.get("url", "")})
            except Exception as e:
                print(f"[pipeline] New match Discord failed for user {user.id}, application {application.id}: {e}")
        queued.append(application.id)

    # Location fallback: the hard location filter in best_profile_match
    # (see matcher.py) is deliberately strict -- great when there's
    # enough location-compatible inventory, but for a narrow profile
    # (e.g. only "Chicago", no Remote) on a run where the discovered
    # pool just doesn't have much there yet, strict filtering alone
    # could mean an empty or near-empty "Closest this run" -- which
    # reads as "this tool found nothing for me" and is a worse
    # experience than a clearly-labeled imperfect result. Only runs
    # when it's actually needed: nothing real was found this run AND
    # the near-miss list has open slots. Never auto-queues an
    # Application from this pass, even for a job that would otherwise
    # meet the score threshold -- these jobs violate an explicit
    # stated preference, so surfacing them for the person to decide on
    # is appropriate; silently treating them as a real match is not.
    FALLBACK_LOCATION_JOB_CAP = 10
    if settings.match_location_fallback and not queued and len(near_miss_candidates) < NEAR_MISS_CAP and not limit_hit:
        already_scored_now_subq = db.query(models.ScoredJob.job_id).filter(
            models.ScoredJob.user_id == user.id
        ).subquery()
        fallback_jobs = db.query(models.Job).filter(
            not_(models.Job.id.in_(already_applied_subq)),
            not_(models.Job.id.in_(already_scored_now_subq)),
            *_open_job_filters(),
        ).order_by(models.Job.discovered_at.desc()).limit(FALLBACK_LOCATION_JOB_CAP).all()

        for job_row in fallback_jobs:
            if len(near_miss_candidates) >= NEAR_MISS_CAP:
                break
            if not skip_usage_metering:
                try:
                    usage.check_and_increment(db, user, "match", 1)
                except HTTPException:
                    limit_hit = True
                    break

            job = {
                "title": job_row.title, "company": job_row.company,
                "location": job_row.location, "url": job_row.url,
                "description": job_row.description,
                "salary_min": job_row.salary_min, "salary_max": job_row.salary_max,
                "salary_currency": job_row.salary_currency, "salary_is_predicted": job_row.salary_is_predicted,
            }
            try:
                best = matcher.best_profile_match(job, user.resume_text, profiles, ignore_location=True)
            except Exception as e:
                print(f"[matcher] location-fallback scoring failed for job {job_row.id} ({job_row.company} — {job_row.title}): {e}")
                usage.decrement(db, user.id, "match", 1)
                continue

            insert_fn = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
            db.execute(
                insert_fn(models.ScoredJob)
                .values(user_id=user.id, job_id=job_row.id)
                .on_conflict_do_nothing(index_elements=["user_id", "job_id"])
            )
            db.commit()

            if best["profile_name"] is None:
                continue  # excluded on company even with location ignored

            near_miss_candidates.append((best["score"], {
                "job_id": job_row.id,
                "title": job_row.title, "company": job_row.company, "url": job_row.url,
                "score": best["score"], "reason": best["reason"],
                "matched_profile": best["profile_name"],
                "salary_min": job_row.salary_min, "salary_max": job_row.salary_max,
                "salary_currency": job_row.salary_currency, "salary_is_predicted": job_row.salary_is_predicted,
                "location_mismatch": True,
                "found_at": datetime.utcnow().isoformat() + "Z",
            }))
            near_miss_candidates.sort(key=lambda t: t[0], reverse=True)
            near_miss_candidates = near_miss_candidates[:NEAR_MISS_CAP]

    # Near-misses are only worth surfacing when nothing real was found --
    # if there are genuine matches to review, a "here's what almost
    # worked" list would just be noise.
    near_misses = [c[1] for c in near_miss_candidates] if not queued else []

    # Persist this run's near-misses so they survive a page refresh
    # (see models.NearMissResult's docstring) -- previously these only
    # lived in frontend React state, wiped the instant the page
    # reloaded, unlike a real Application from the same run which
    # already persists correctly. Always replaces every prior row for
    # this user, even down to zero -- an empty near-miss list (a real
    # match was found, or genuinely nothing came close) is itself the
    # correct current state to show, not something to leave stale.
    db.query(models.NearMissResult).filter_by(user_id=user.id).delete()
    for nm in near_misses:
        db.add(models.NearMissResult(
            user_id=user.id, job_id=nm["job_id"], score=nm["score"],
            reason=nm["reason"], matched_profile=nm["matched_profile"],
            location_mismatch=nm.get("location_mismatch", False),
        ))
    db.commit()

    rise_index.award_points(db, user, "run_search", "Ran a job search")
    return {
        "queued_application_ids": queued, "usage_limit_reached": limit_hit,
        "skipped_reason": None, "near_misses": near_misses, "hit_job_cap": hit_job_cap, "off_target": off_target,
    }


def send_daily_digests(db: Session) -> dict:
    """For every user on notification_preference='daily_digest', emails
    one summary of every match queued since their last digest -- rather
    than the immediate per-match email 'every_match' users get. Queried
    per-user against last_digest_sent_at (not a fixed 24h window), so
    this stays correct regardless of when in the day matches actually
    landed -- manual 'Find new matches' clicks happen at arbitrary
    times, not just during the scheduled run.

    Meant to run once daily, after the scheduled matching run, via
    POST /internal/send-digests -- same secret-gated, externally-
    triggered pattern as scheduled-run and culture-bot-run."""
    users = db.query(models.User).filter_by(notification_preference="daily_digest").all()
    sent = 0

    for user in users:
        since = user.last_digest_sent_at or (datetime.utcnow() - timedelta(days=1))
        rows = db.query(models.Application, models.Job).join(
            models.Job, models.Application.job_id == models.Job.id
        ).filter(
            models.Application.user_id == user.id,
            models.Application.created_at > since,
            models.Application.match_score >= (user.notification_min_score or 0),
        ).all()

        matches = [
            {
                "title": job.title, "company": job.company, "location": job.location,
                "match_score": app_row.match_score, "match_reason": app_row.match_reason, "url": job.url,
                "salary_min": job.salary_min, "salary_max": job.salary_max,
                "salary_currency": job.salary_currency, "salary_is_predicted": job.salary_is_predicted,
            }
            for app_row, job in rows
        ]

        if matches:
            channel = user.notification_channel or "email"
            if channel in ("email", "both"):
                try:
                    notifier.notify_digest(user.notify_email or user.email, matches)
                    sent += 1
                except Exception as e:
                    print(f"[pipeline] Digest email failed for user {user.id}: {e}")
            if channel in ("sms", "both") and user.sms_consent:
                try:
                    sms.notify_digest_sms(user.phone, len(matches))
                    sent += 1
                except Exception as e:
                    print(f"[pipeline] Digest SMS failed for user {user.id}: {e}")
            try:
                discord_notify.notify_digest(db, user, matches)
            except Exception as e:
                print(f"[pipeline] Digest Discord failed for user {user.id}: {e}")

        user.last_digest_sent_at = datetime.utcnow()
        db.commit()

    return {"digests_sent": sent}



def send_smart_alerts(db: Session, now: datetime | None = None) -> dict:
    """Hourly. For each person on smart alerts whose chosen hour it is (in
    their own time zone), emails one digest of everything new that was not
    already sent as an instant alert, best first. Sends nothing when nothing
    is new, apart from one short "quiet week" note at most weekly."""
    from app.services import job_alerts
    now = now or datetime.utcnow()
    sent = quiet = 0
    for user in db.query(models.User).filter_by(notification_preference="smart").all():
        if not job_alerts.is_due(user, now):
            continue
        since = user.last_digest_sent_at or (now - timedelta(days=2))
        rows = db.query(models.Application, models.Job).join(
            models.Job, models.Application.job_id == models.Job.id
        ).filter(
            models.Application.user_id == user.id,
            models.Application.created_at > since,
            models.Application.alerted_at.is_(None),
            models.Application.match_score >= (user.notification_min_score or 0),
        ).all()
        matches = [{
            "title": j.title, "company": j.company, "location": j.location, "match_score": a.match_score,
            "match_reason": a.match_reason, "url": j.url, "posted_at": j.posted_at,
            "salary_min": j.salary_min, "salary_max": j.salary_max, "salary_currency": j.salary_currency,
            "salary_is_predicted": j.salary_is_predicted,
        } for a, j in rows]
        to = user.notify_email or user.email
        channel = user.notification_channel or "email"
        try:
            if matches:
                chosen = job_alerts.choose(matches, user.alert_instant_min_score or 85)
                if channel in ("email", "both"):
                    notifier.send_alert_digest(to, job_alerts.subject_for(chosen), job_alerts.digest_text(chosen, now),
                                               job_alerts.digest_html(chosen, now))
                    sent += 1
                if channel in ("sms", "both") and user.sms_consent:
                    sms.notify_digest_sms(user.phone, len(matches))
                try:
                    # Discord is its own opt-in (matches_enabled), so it is not tied to the email channel.
                    discord_notify.notify_digest(db, user, matches)
                except Exception as e:
                    print(f"[pipeline] Smart digest Discord failed for user {user.id}: {e}")
                user.last_digest_sent_at = now
            elif user.last_digest_sent_at is None:
                user.last_digest_sent_at = now   # first day: start the clock, no "quiet" note yet
            elif channel in ("email", "both") and now - user.last_digest_sent_at >= job_alerts.QUIET_EVERY \
                    and not _recent_quiet_note(db, to, now):
                profiles = job_alerts.profiles_of(db.query(models.SearchProfile).filter_by(user_id=user.id).all())
                notifier.send_email(to, "Nothing new this week, and how to widen your search",
                                    job_alerts.quiet_text(job_alerts.widen_suggestion(profiles)), kind="alert_quiet")
                quiet += 1
                user.last_digest_sent_at = now
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"[pipeline] Smart alert failed for user {user.id}: {e}")
    return {"digests_sent": sent, "quiet_notes": quiet}


def _recent_quiet_note(db: Session, to_addr: str, now: datetime) -> bool:
    from app.services import job_alerts
    return db.query(models.EmailLog.id).filter(
        models.EmailLog.kind == "alert_quiet", models.EmailLog.to_addr == (to_addr or "")[:200],
        models.EmailLog.created_at > now - job_alerts.QUIET_EVERY,
    ).first() is not None
