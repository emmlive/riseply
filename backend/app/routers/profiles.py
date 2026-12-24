import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas
from app.security import get_current_user
from app.services import resume_roles, usage

router = APIRouter(prefix="/profiles", tags=["profiles"])


def _to_out(p: models.SearchProfile) -> schemas.SearchProfileOut:
    return schemas.SearchProfileOut(
        id=p.id,
        name=p.name,
        titles=json.loads(p.titles),
        locations=json.loads(p.locations),
        seniority=json.loads(p.seniority),
        min_match_score=p.min_match_score,
        exclude_companies=json.loads(p.exclude_companies),
        keywords_required=json.loads(p.keywords_required),
        keywords_excluded=json.loads(p.keywords_excluded),
        active=p.active,
        radius_miles=p.radius_miles,
    )


@router.get("", response_model=list[schemas.SearchProfileOut])
def list_profiles(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(models.SearchProfile).filter_by(user_id=user.id).all()
    return [_to_out(p) for p in rows]


@router.post("/from-resume")
def roles_from_resume(
    payload: schemas.RolesFromResumeIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Job titles this person's own resume supports, to start a search from. Nothing is created here:
    the page lets them pick titles, then saves a normal search profile."""
    if payload.resume_id is not None:
        base = db.query(models.Resume).filter_by(id=payload.resume_id, user_id=user.id).first()
        if not base:
            raise HTTPException(status_code=404, detail="That resume wasn't found. Pick one from your list.")
    else:
        base = db.query(models.Resume).filter_by(user_id=user.id, is_default=True).first()
    text = ((base.resume_text if base else user.resume_text) or "").strip()
    if len(text) < 200:
        raise HTTPException(status_code=400, detail="Add your resume first (Resume page), then come back to find roles that fit it.")
    have: list[str] = []
    for p in db.query(models.SearchProfile).filter_by(user_id=user.id).all():
        have += json.loads(p.titles or "[]")
    usage.check_and_increment(db, user, "resume_roles", 1)
    try:
        out = resume_roles.suggest(text, have)
    except ValueError as e:
        usage.decrement(db, user.id, "resume_roles", 1)
        raise HTTPException(status_code=502, detail=f"{e} This attempt wasn't counted. Try again.")
    except Exception as e:
        usage.decrement(db, user.id, "resume_roles", 1)
        print(f"[resume-roles] failed for user {user.id}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't read your resume right now. This attempt wasn't counted. Try again shortly.")
    out["location"] = (user.location or "").strip()
    return out


@router.post("", response_model=schemas.SearchProfileOut)
def create_profile(
    payload: schemas.SearchProfileIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    existing_count = db.query(models.SearchProfile).filter_by(user_id=user.id).count()
    limit = usage.max_search_profiles(user)
    if existing_count >= limit:
        upgrade_hint = "" if usage.is_pro(user) else " Upgrade to Pro for more."
        raise HTTPException(
            status_code=429,
            detail=f"You've reached your plan's limit of {limit} search profile(s).{upgrade_hint}",
        )

    p = models.SearchProfile(
        user_id=user.id,
        name=payload.name,
        titles=json.dumps(payload.titles),
        locations=json.dumps(payload.locations),
        seniority=json.dumps(payload.seniority),
        min_match_score=payload.min_match_score,
        exclude_companies=json.dumps(payload.exclude_companies),
        keywords_required=json.dumps(payload.keywords_required),
        keywords_excluded=json.dumps(payload.keywords_excluded),
        active=payload.active,
        radius_miles=payload.radius_miles,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _to_out(p)


@router.put("/{profile_id}", response_model=schemas.SearchProfileOut)
def update_profile(
    profile_id: int,
    payload: schemas.SearchProfileIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    p = db.query(models.SearchProfile).filter_by(id=profile_id, user_id=user.id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Profile not found")

    p.name = payload.name
    p.titles = json.dumps(payload.titles)
    p.locations = json.dumps(payload.locations)
    p.seniority = json.dumps(payload.seniority)
    p.min_match_score = payload.min_match_score
    p.exclude_companies = json.dumps(payload.exclude_companies)
    p.keywords_required = json.dumps(payload.keywords_required)
    p.keywords_excluded = json.dumps(payload.keywords_excluded)
    p.active = payload.active
    p.radius_miles = payload.radius_miles
    db.commit()
    db.refresh(p)
    return _to_out(p)


@router.delete("/{profile_id}")
def delete_profile(
    profile_id: int,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    p = db.query(models.SearchProfile).filter_by(id=profile_id, user_id=user.id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Profile not found")
    db.delete(p)
    db.commit()
    return {"deleted": True}
