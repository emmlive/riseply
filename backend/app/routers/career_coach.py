import json
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas
from app.security import get_current_user
from app.services import career_coach as career_coach_service
from app.services import usage, rise_index, safety_flags
from app.services import library as library_service
from app.services import screenshots as screenshots_service
from app.services import lesson_export, doc_export
from app.services import visuals as visuals_service
from app.services import discord_notify
from app.services import videos as videos_service
from app.services import define as define_service
from app.services import coach_notebook, lesson as lesson_service, study_quiz, syllabus
from app.services import lesson_map as lesson_map_service
from app.routers import coach_courses

# The individual-product AI Career Coach. Mirrors the Enterprise Job
# Buddy coaching endpoints (routers/job_buddy.py) in shape and in its
# metering discipline -- check_and_increment BEFORE the model call,
# decrement on failure -- but is anchored to a target role the person
# names, not to an Application. See models.CareerCoachSession.
router = APIRouter(prefix="/career-coach", tags=["career-coach"])

ACTION = "career_coach_message"


def _notebook_items(db: Session, user: models.User, session_type: str) -> list[dict]:
    """The coach's notes for learning sessions, when the person keeps them on."""
    if session_type in career_coach_service.IN_CHARACTER:
        return []
    row = coach_notebook.get_row(db, user.id)
    return coach_notebook.items_of(row) if row.enabled else []


def _get_owned_session(db: Session, session_id: int, user_id: int) -> models.CareerCoachSession:
    session = db.query(models.CareerCoachSession).filter_by(id=session_id, user_id=user_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Coaching session not found")
    return session


def _history(db: Session, session_id: int, user_id: int) -> list[models.CareerCoachMessage]:
    return db.query(models.CareerCoachMessage).filter_by(
        session_id=session_id, user_id=user_id
    ).order_by(models.CareerCoachMessage.created_at.asc(), models.CareerCoachMessage.id.asc()).all()


def _active_library(db: Session) -> list[models.LibraryItem]:
    return db.query(models.LibraryItem).filter(models.LibraryItem.active.is_(True)).all()


def _active_screenshots(db: Session) -> list[models.Screenshot]:
    return db.query(models.Screenshot).filter(models.Screenshot.active.is_(True)).all()


def _delivery_of(m: models.CareerCoachMessage) -> schemas.DeliveryStats | None:
    if not (m.delivery or "").strip():
        return None
    try:
        return schemas.DeliveryStats(**json.loads(m.delivery))
    except Exception:
        return None


def _messages_out(db: Session, rows: list[models.CareerCoachMessage]) -> list[schemas.CareerCoachMessageOut]:
    """Resolves [[lib:ID]] markers in coach messages into real Library
    items (see services/library.py). One batched lookup for the whole
    transcript; markers pointing at deleted/hidden items just vanish."""
    ids = {int(i) for m in rows for i in library_service.MARKER_RE.findall(m.content or "")}
    by_id = {}
    if ids:
        by_id = {i.id: i for i in db.query(models.LibraryItem).filter(models.LibraryItem.id.in_(ids)).all()}
    shot_ids = {int(i) for m in rows for i in screenshots_service.MARKER_RE.findall(m.content or "")}
    shots_by_id = {}
    if shot_ids:   # image bytes are deferred columns, so this loads captions only
        shots_by_id = {i.id: i for i in db.query(models.Screenshot).filter(models.Screenshot.id.in_(shot_ids)).all()}
    out = []
    for m in rows:
        text, items = library_service.resolve(m.content or "", by_id)
        text, shot, shot_after = screenshots_service.extract_placed(text, shots_by_id)
        text, visual, after = visuals_service.extract_placed(text)
        out.append(schemas.CareerCoachMessageOut(
            id=m.id, role=m.role, content=text, created_at=m.created_at,
            resources=[schemas.LibraryItemOut.model_validate(i) for i in items],
            visual=visual, visual_after=after if visual else None,
            screenshot=schemas.ScreenshotOut.model_validate(shot) if shot else None,
            screenshot_after=shot_after if shot else None,
            delivery=_delivery_of(m),
        ))
    return out


@router.get("/sessions", response_model=list[schemas.CareerCoachSessionOut])
def list_sessions(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return db.query(models.CareerCoachSession).filter_by(user_id=user.id).order_by(
        models.CareerCoachSession.created_at.desc(), models.CareerCoachSession.id.desc()
    ).all()


@router.post("/sessions", response_model=schemas.CareerCoachStartResponse)
def start_session(
    payload: schemas.CareerCoachStartRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if not user.resume_text.strip():
        raise HTTPException(status_code=400, detail="Add your resume before starting a coaching session.")

    course = module = None
    module_brief = ""
    if payload.course_id is not None:
        course = coach_courses.get_owned(db, payload.course_id, user.id)
        found = syllabus.module_of(coach_courses.course_data(course), payload.module_id)
        if not found:
            raise HTTPException(status_code=404, detail="Module not found in this course")
        module = found[1]
        module_brief = syllabus.brief(coach_courses.course_data(course), payload.module_id, test_out=payload.test_out)
        payload.session_type = "upskill"
        payload.target_role = course.target_role
        payload.topic = module["title"]

    usage.check_and_increment(db, user, ACTION, 1)
    target_role = payload.target_role.strip()
    notes = _notebook_items(db, user, payload.session_type)
    quiz = []
    if payload.session_type in lesson_service.LESSON_TYPES and (payload.quiz_all or payload.quiz_folder_id is not None):
        quiz = study_quiz.pick(db, user.id, payload.quiz_folder_id, payload.quiz_all)
    offered = library_service.retrieve(_active_library(db), f"{target_role} {payload.topic}")
    offered_shots = screenshots_service.retrieve(_active_screenshots(db), f"{target_role} {payload.topic}")
    try:
        result = career_coach_service.start_session(
            payload.session_type, target_role, payload.topic, user.resume_text, library=offered,
            learning_style=payload.learning_style, voice=payload.voice, notebook=notes,
            quiz_notes=quiz, module=module_brief, screenshots=offered_shots,
        )
    except Exception as e:
        usage.decrement(db, user.id, ACTION, 1)
        print(f"[career-coach] Session start failed for user {user.id}: {e}")
        raise HTTPException(
            status_code=502,
            detail="Couldn't start a coaching session right now — this attempt wasn't counted against your limit. Try again shortly.",
        )

    session = models.CareerCoachSession(
        user_id=user.id, session_type=payload.session_type,
        target_role=payload.target_role.strip(), topic=result["topic"],
        learning_style=payload.learning_style,
        plan=lesson_service.dump(module["objectives"]) if module else (lesson_service.dump(result["goals"]) if result.get("goals") else ""),
        quiz_notes=study_quiz.dump_ids(quiz),
        course_id=course.id if course else None, module_id=module["id"] if module else "",
        test_out=bool(payload.test_out and course),
        time_limit_min=payload.time_limit_min if payload.time_limit_min is not None else (module["minutes"] if module else 0),
    )
    if module:
        session.topic = module["title"]
    db.add(session)
    db.commit()
    db.refresh(session)

    opening_text, wants = screenshots_service.guard(result["opening_message"], {i.id for i in offered_shots})
    screenshots_service.record_wants(db, wants, session.topic)
    opening_text = visuals_service.sanitize(
        library_service.strip_unoffered_markers(opening_text, {i.id for i in offered})
    )
    opening_text = career_coach_service.limit_cues(opening_text)
    opening_text = career_coach_service.strip_praise_opener(opening_text, payload.session_type)
    if payload.voice:
        opening_text = career_coach_service.plain_for_voice(opening_text)
    flag = safety_flags.scan(opening_text)
    opening = models.CareerCoachMessage(
        session_id=session.id, user_id=user.id, role="assistant",
        content=opening_text, flagged=bool(flag), flag_reason=flag,
    )
    db.add(opening)
    db.commit()
    db.refresh(opening)
    return schemas.CareerCoachStartResponse(session=session, opening_message=_messages_out(db, [opening])[0])


@router.get("/sessions/{session_id}/messages", response_model=list[schemas.CareerCoachMessageOut])
def get_messages(
    session_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _get_owned_session(db, session_id, user.id)
    return _messages_out(db, _history(db, session_id, user.id))


@router.get("/sessions/{session_id}/library", response_model=list[schemas.LibraryItemOut])
def session_library(
    session_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Library resources relevant to this session's role and topic -- the
    'extra learning' shelf shown beside the chat, independent of whether
    the coach happened to recommend anything in conversation."""
    session = _get_owned_session(db, session_id, user.id)
    return library_service.retrieve(_active_library(db), f"{session.target_role} {session.topic}", limit=5)


@router.post("/sessions/{session_id}/messages", response_model=schemas.CareerCoachMessageOut)
def send_message(
    session_id: int,
    payload: schemas.CareerCoachMessageRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    session = _get_owned_session(db, session_id, user.id)
    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="This coaching session has already been completed.")

    usage.check_and_increment(db, user, ACTION, 1)

    history = [{"role": m.role, "content": m.content} for m in _history(db, session_id, user.id)]
    notes = _notebook_items(db, user, session.session_type)
    offered = library_service.retrieve(
        _active_library(db), f"{session.target_role} {session.topic} {payload.message}",
    )
    offered_shots = screenshots_service.retrieve(
        _active_screenshots(db), f"{session.target_role} {session.topic} {payload.message}",
    )

    module_brief = ""
    if session.course_id and session.module_id:
        course = db.query(models.CoachCourse).filter_by(id=session.course_id, user_id=user.id).first()
        if course:
            module_brief = syllabus.brief(coach_courses.course_data(course), session.module_id, test_out=bool(session.test_out))

    user_flag = safety_flags.scan(payload.message)
    shown = payload.message + (f"\n\n[Attached {len(payload.images)} picture{'s' if len(payload.images) > 1 else ''}]" if payload.images else "")
    db.add(models.CareerCoachMessage(
        session_id=session_id, user_id=user.id, role="user", content=shown,
        flagged=bool(user_flag), flag_reason=user_flag,
        delivery=payload.delivery.model_dump_json() if payload.delivery else "",
    ))
    db.commit()

    try:
        reply_text = career_coach_service.reply(
            session.session_type, session.target_role, session.topic,
            user.resume_text, history, payload.message, library=offered,
            learning_style=session.learning_style or "auto", style=payload.style, voice=payload.voice,
            visual_kind=payload.visual_kind, notebook=notes, plan=session.lesson,
            quiz_notes=study_quiz.load(db, user.id, session.quiz_notes), quiz_finished=bool(session.quiz_result),
            interrupted=payload.interrupted, heard_up_to=payload.heard_up_to, module=module_brief,
            images=[i.model_dump() for i in payload.images] or None,
            minutes_left=payload.minutes_left, screenshots=offered_shots,
        )
        reply_text, quiz_result = study_quiz.extract_result(reply_text)
        if quiz_result and not session.quiz_result:
            session.quiz_result = quiz_result
            db.commit()
        plan = session.lesson
        if plan and session.session_type in lesson_service.LESSON_TYPES:
            reply_text, done = lesson_service.extract_covered(reply_text, len(plan["goals"]))
            if done - set(plan.get("covered") or []):
                session.plan = lesson_service.dump(plan["goals"], set(plan.get("covered") or []) | done)
                db.commit()
        else:
            reply_text, _ = lesson_service.extract_covered(reply_text, 0)
        reply_text, wants = screenshots_service.guard(reply_text, {i.id for i in offered_shots})
        screenshots_service.record_wants(db, wants, session.topic)
        reply_text = visuals_service.sanitize(
            library_service.strip_unoffered_markers(reply_text, {i.id for i in offered})
        )
        reply_text = career_coach_service.limit_cues(reply_text)
        reply_text = career_coach_service.strip_praise_opener(reply_text, session.session_type)
        if payload.voice:
            reply_text = career_coach_service.plain_for_voice(reply_text)
    except Exception as e:
        usage.decrement(db, user.id, ACTION, 1)
        print(f"[career-coach] Reply generation failed for session {session_id}: {e}")
        raise HTTPException(
            status_code=502,
            detail="Coach couldn't respond right now — this attempt wasn't counted against your limit. Your message was saved; try sending again.",
        )

    reply_flag = safety_flags.scan(reply_text)
    reply_msg = models.CareerCoachMessage(
        session_id=session_id, user_id=user.id, role="assistant", content=reply_text,
        flagged=bool(reply_flag), flag_reason=reply_flag,
    )
    db.add(reply_msg)
    db.commit()
    db.refresh(reply_msg)
    out = _messages_out(db, [reply_msg])[0]
    out.lesson = session.lesson
    out.quiz_result = session.quiz_result or ""
    plan = session.lesson
    if session.course_id and plan and len(set(plan.get("covered") or [])) >= len(plan["goals"]):
        # Every objective is covered: the module is done, so hand over its recap.
        full = history + [{"role": "user", "content": payload.message}, {"role": "assistant", "content": reply_text}]
        out.recap = coach_courses.ensure_recap(db, session, user, full)
    return out


@router.post("/sessions/{session_id}/complete", response_model=schemas.CareerCoachSessionOut)
def complete_session(
    session_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    session = _get_owned_session(db, session_id, user.id)
    if session.status != "in_progress":
        return session

    rows = _history(db, session_id, user.id)
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Exchange at least one reply before ending the session.")
    history = [{"role": m.role, "content": m.content, "delivery": _delivery_of(m)} for m in rows]

    usage.check_and_increment(db, user, ACTION, 1)
    nb_row = None
    remember = False
    if session.session_type not in career_coach_service.IN_CHARACTER:
        nb_row = coach_notebook.get_row(db, user.id)
        remember = bool(nb_row.enabled)
    try:
        result = career_coach_service.finish_session(
            session.session_type, session.target_role, session.topic, user.resume_text, history,
            notebook=coach_notebook.items_of(nb_row) if remember else None, remember=remember,
        )
    except Exception as e:
        usage.decrement(db, user.id, ACTION, 1)
        print(f"[career-coach] Scoring failed for session {session_id}: {e}")
        raise HTTPException(
            status_code=502,
            detail="Couldn't score this session right now — this attempt wasn't counted against your limit. Try ending it again shortly.",
        )

    if session.course_id and not session.recap:
        coach_courses.ensure_recap(db, session, user, [{"role": h["role"], "content": h["content"]} for h in history])
    session.status = "completed"
    session.score = result["score"]
    session.feedback = result["feedback"]
    session.completed_at = datetime.utcnow()
    if remember:
        try:
            session.homework = coach_notebook.save_update(db, nb_row, result.get("notebook"))
        except Exception as e:
            db.rollback()
            print(f"[career-coach] Notebook update failed for user {user.id}: {e}")
            session.status = "completed"
    db.commit()
    db.refresh(session)
    rise_index.award_points(db, user, "career_coach_session_completed", "Completed a Career Coach session")
    # Optional Discord follow-up (no-op unless they've connected Discord).
    background_tasks.add_task(discord_notify.send_session_followup, session.id)
    return session


@router.get("/sessions/{session_id}/notes", response_model=schemas.CareerCoachNoteOut)
def get_notes(
    session_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _get_owned_session(db, session_id, user.id)
    note = db.query(models.CareerCoachNote).filter_by(session_id=session_id, user_id=user.id).first()
    return note or schemas.CareerCoachNoteOut()


_EXPORT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "md": "text/markdown; charset=utf-8",
}


@router.get("/sessions/{session_id}/download")
def download_notes(
    session_id: int,
    format: str = "pdf",
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """The lesson as a file to study from later: what the coach covered, the
    module recap, the person's own notepad and the library reading it pointed
    to. Not metered, no model call, and only the owner can download it."""
    if format not in _EXPORT_TYPES:
        raise HTTPException(status_code=400, detail="Choose PDF, Word or text.")
    session = _get_owned_session(db, session_id, user.id)
    msgs = _messages_out(db, _history(db, session_id, user.id))
    if not any(m.role == "assistant" and (m.content or "").strip() for m in msgs):
        raise HTTPException(status_code=400, detail="There's nothing to download yet. Ask the coach something first.")
    note = db.query(models.CareerCoachNote).filter_by(session_id=session_id, user_id=user.id).first()
    recap = schemas.CareerCoachSessionOut.model_validate(session).recap
    md = lesson_export.lesson_markdown(session, msgs, note.content if note else "", recap, type_label=session.session_type.title())
    body = lesson_export.render(md, format, session.topic or "Lesson notes")
    body = body.encode("utf-8") if isinstance(body, str) else body
    return Response(content=body, media_type=_EXPORT_TYPES[format], headers={
        "Content-Disposition": f'attachment; filename="{doc_export.safe_name((session.topic or "lesson") + " lesson notes", format)}"',
        "Cache-Control": "no-store",
    })


@router.put("/sessions/{session_id}/notes", response_model=schemas.CareerCoachNoteOut)
def save_notes(
    session_id: int,
    payload: schemas.CareerCoachNoteIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # Not metered and works on completed sessions too -- people keep
    # annotating after the score. The notes are never sent to the model.
    _get_owned_session(db, session_id, user.id)
    note = db.query(models.CareerCoachNote).filter_by(session_id=session_id, user_id=user.id).first()
    if note:
        note.content = payload.content
        note.updated_at = datetime.utcnow()
    else:
        note = models.CareerCoachNote(session_id=session_id, user_id=user.id, content=payload.content)
        db.add(note)
    db.commit()
    db.refresh(note)
    return note


@router.put("/sessions/{session_id}/clock", response_model=schemas.CareerCoachSessionOut)
def save_clock(
    session_id: int,
    payload: schemas.CareerCoachClockIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """The page reports time spent working in the session every half minute.
    Not metered. Time only goes up, and by at most 10 minutes per report, so a
    stale tab or a bad value cannot rewrite the total."""
    s = _get_owned_session(db, session_id, user.id)
    if s.status == "in_progress":
        s.active_seconds = max(s.active_seconds or 0, min(payload.active_seconds, (s.active_seconds or 0) + 600))
    if payload.time_limit_min is not None:
        s.time_limit_min = payload.time_limit_min
    if payload.timer_state is not None and s.status == "in_progress":
        s.timer_state = payload.timer_state
    db.commit()
    db.refresh(s)
    return s


def _delete_sessions(db: Session, user_id: int, ids: list[int]) -> int:
    """Remove sessions with their transcript and notepad. Study notes the person
    saved from them are separate copies and stay (just unlinked)."""
    if not ids:
        return 0
    db.query(models.CareerCoachMessage).filter(
        models.CareerCoachMessage.user_id == user_id, models.CareerCoachMessage.session_id.in_(ids)
    ).delete(synchronize_session=False)
    db.query(models.CareerCoachNote).filter(
        models.CareerCoachNote.user_id == user_id, models.CareerCoachNote.session_id.in_(ids)
    ).delete(synchronize_session=False)
    db.query(models.StudyNote).filter(
        models.StudyNote.user_id == user_id, models.StudyNote.session_id.in_(ids)
    ).update({"session_id": None}, synchronize_session=False)
    n = db.query(models.CareerCoachSession).filter(
        models.CareerCoachSession.user_id == user_id, models.CareerCoachSession.id.in_(ids)
    ).delete(synchronize_session=False)
    db.commit()
    return n


@router.put("/sessions/{session_id}/flag", response_model=schemas.CareerCoachSessionOut)
def set_flag(
    session_id: int,
    payload: schemas.CareerCoachFlagIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Mark a session: continue (green), keep (blue), discard (red), or clear it."""
    s = _get_owned_session(db, session_id, user.id)
    s.flag = payload.flag
    db.commit()
    db.refresh(s)
    return s


@router.post("/sessions/delete-discarded")
def delete_discarded(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Delete every session the person marked as not keeping."""
    ids = [r[0] for r in db.query(models.CareerCoachSession.id).filter_by(user_id=user.id, flag="discard").all()]
    return {"deleted": _delete_sessions(db, user.id, ids)}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    s = _get_owned_session(db, session_id, user.id)
    _delete_sessions(db, user.id, [s.id])


# --- The lesson mind map (see services/lesson_map.py) ---------------------
ROLE_PLAY = ("interview", "negotiation")


def _map_of(session: models.CareerCoachSession) -> dict:
    return lesson_map_service.load(session.lesson_map, session.topic or session.target_role)


@router.get("/sessions/{session_id}/map", response_model=schemas.LessonMapOut)
def get_lesson_map(session_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return _map_of(_get_owned_session(db, session_id, user.id))


@router.post("/sessions/{session_id}/map", response_model=schemas.LessonMapUpdateOut)
def update_lesson_map(
    session_id: int,
    payload: schemas.LessonMapUpdateIn | None = Body(default=None),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Adds what the coach just taught (or, with no message_id, the whole lesson
    so far) to the map. Only additions: nothing already on the map changes.
    Counted per update; given back if the model fails."""
    session = _get_owned_session(db, session_id, user.id)
    if session.session_type in ROLE_PLAY:
        raise HTTPException(status_code=400, detail="Mind maps are for learning sessions, not role-plays.")
    rows = _history(db, session_id, user.id)
    message_id = payload.message_id if payload else None
    if message_id is not None:
        rows = [m for m in rows if m.id == message_id and m.role == "assistant"]
        if not rows:
            raise HTTPException(status_code=404, detail="Message not found")
    else:
        rows = [m for m in rows if m.role == "assistant"]
    texts = [t for t in (lesson_map_service.strip_markers(m.content) for m in rows) if len(t) >= 40]
    current = _map_of(session)
    if not texts:
        return schemas.LessonMapUpdateOut(map=current, added=0)

    # A long lesson is read in a few pieces, newest last; the most recent ones if there are many.
    pieces, buf = [], ""
    for t in texts:
        if buf and len(buf) + len(t) > lesson_map_service.MAX_REPLY:
            pieces.append(buf)
            buf = ""
        buf = f"{buf}\n\n{t}".strip()
    pieces.append(buf)
    pieces = [p[:lesson_map_service.MAX_REPLY] for p in pieces[-4:]]

    usage.check_and_increment(db, user, "lesson_map", 1)
    added = 0
    try:
        for piece in pieces:
            current, n = lesson_map_service.merge(current, lesson_map_service.ask_model(current, piece, session.topic or session.target_role))
            added += n
    except Exception as e:
        usage.decrement(db, user.id, "lesson_map", 1)
        print(f"[lesson-map] update failed for session {session_id}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't update the map just now. Try again.")
    session.lesson_map = lesson_map_service.dump(current)
    db.commit()
    return schemas.LessonMapUpdateOut(map=current, added=added)


@router.delete("/sessions/{session_id}/map", response_model=schemas.LessonMapOut)
def clear_lesson_map(session_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = _get_owned_session(db, session_id, user.id)
    session.lesson_map = ""
    db.commit()
    return _map_of(session)


@router.get("/sessions/{session_id}/diagram")
def get_diagram(session_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    s = _get_owned_session(db, session_id, user.id)
    try:
        data = json.loads(s.diagram or "")
    except Exception:
        data = None
    return data if isinstance(data, dict) else {"items": [], "links": [], "note": ""}


@router.put("/sessions/{session_id}/diagram")
def save_diagram(session_id: int, payload: schemas.DiagramIn, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    """Keep the person's diagram with the session so it survives a reload and
    shows up when they reopen the lesson. Not metered; never sent to the model
    except when they choose to send it as a message."""
    s = _get_owned_session(db, session_id, user.id)
    ids = {i.id for i in payload.items}
    links = [l for l in payload.links if l.from_ in ids and l.to in ids]   # drop arrows to deleted shapes
    s.diagram = json.dumps({
        "items": [i.model_dump() for i in payload.items],
        "links": [{"id": l.id, "from": l.from_, "to": l.to, "label": l.label, "note": l.note, "dir": l.dir, "style": l.style} for l in links],
        "note": payload.note,
    })
    db.commit()
    return json.loads(s.diagram)


@router.get("/videos", response_model=schemas.CoachVideosOut)
def coach_videos(
    q: str = Query(..., min_length=2, max_length=100),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Real, embeddable YouTube videos for a topic, found by search (the model
    never names videos). Always returns a link to the YouTube search too, so it
    works with no API key and when the monthly in-app allowance is used up.
    Cached results are free; only a fresh YouTube search is metered."""
    query = videos_service.normalize(q)
    if len(query) < 2:
        raise HTTPException(status_code=422, detail="Say what you want a video about.")
    out = {"query": query, "videos": [], "search_url": videos_service.search_url(query), "note": ""}
    if not videos_service.enabled():
        return out
    found = videos_service.cached(db, query)
    if found is None:
        try:
            usage.check_and_increment(db, user, "coach_video", 1)
        except HTTPException:
            out["note"] = "You've used this month's in-app videos. The YouTube link still works."
            return out
        try:
            found = videos_service.fetch(query)
        except Exception as e:
            usage.decrement(db, user.id, "coach_video", 1)
            print(f"[videos] YouTube search failed for {query!r}: {e}")
            out["note"] = "Couldn't load videos just now. The YouTube link still works."
            return out
        videos_service.save(db, query, found)
    out["videos"] = found
    if not found:
        out["note"] = "No embeddable videos found for that. Try the YouTube link or different words."
    return out


@router.post("/define", response_model=schemas.CoachDefineOut)
def define_term(payload: schemas.CoachDefineRequest, db: Session = Depends(get_db),
                user: models.User = Depends(get_current_user)):
    """What does this word mean? A short plain-language answer for something
    the person is reading in a lesson. Counted per lookup; given back if the
    model fails."""
    term = define_service.clean_term(payload.term)
    if not define_service.usable_term(term):
        raise HTTPException(status_code=422, detail="Select a word or short phrase to look up.")
    usage.check_and_increment(db, user, "coach_define", 1)
    try:
        found = define_service.lookup(term, payload.context, payload.topic)
    except Exception as e:
        usage.decrement(db, user.id, "coach_define", 1)
        print(f"[define] lookup failed for {term!r}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't look that up just now. Try again.")
    if not found:
        usage.decrement(db, user.id, "coach_define", 1)
        raise HTTPException(status_code=422, detail="That doesn't look like a term I can define. Try a word or short phrase.")
    return schemas.CoachDefineOut(term=term, **found)


# --- What the coach remembers (see services/coach_notebook.py) -----------
def _notebook_out(row: models.CoachNotebook) -> schemas.CoachNotebookOut:
    return schemas.CoachNotebookOut(enabled=bool(row.enabled), items=coach_notebook.items_of(row))


@router.get("/notebook", response_model=schemas.CoachNotebookOut)
def get_notebook(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return _notebook_out(coach_notebook.get_row(db, user.id))


@router.put("/notebook", response_model=schemas.CoachNotebookOut)
def set_notebook(payload: schemas.CoachNotebookSettings, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    row = coach_notebook.get_row(db, user.id)
    row.enabled = payload.enabled
    db.commit()
    return _notebook_out(row)


@router.delete("/notebook/{item_id}", response_model=schemas.CoachNotebookOut)
def delete_notebook_item(item_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    row = coach_notebook.get_row(db, user.id)
    row.items = json.dumps([i for i in coach_notebook.items_of(row) if i["id"] != item_id])
    db.commit()
    return _notebook_out(row)


@router.delete("/notebook", response_model=schemas.CoachNotebookOut)
def clear_notebook(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    row = coach_notebook.get_row(db, user.id)
    row.items = "[]"
    db.commit()
    return _notebook_out(row)
