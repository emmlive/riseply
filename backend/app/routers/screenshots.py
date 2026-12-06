from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas
from app.security import get_current_user, get_current_admin
from app.services import screenshots as shots

# The Screenshot Library: real screenshots the Career Coach may show while
# teaching (see services/screenshots.py). Only platform admins manage it;
# any signed-in learner can load an image that is active.
router = APIRouter(prefix="/screenshots", tags=["screenshots"])


def _tags(raw: str) -> str:
    out = []
    for t in (raw or "").split(","):
        t = t.strip().lower()
        if t and len(t) <= 40 and t not in out:
            out.append(t)
    return ",".join(out[:8])


def _clean(value: str, limit: int) -> str:
    return (value or "").strip()[:limit]


@router.get("", response_model=list[schemas.ScreenshotOut])
def list_screenshots(
    db: Session = Depends(get_db),
    _admin: models.User = Depends(get_current_admin),
):
    return db.query(models.Screenshot).order_by(models.Screenshot.application.asc(), models.Screenshot.title.asc()).all()


@router.get("/wishes", response_model=list[schemas.ScreenshotWishOut])
def list_wishes(
    include_resolved: bool = False,
    db: Session = Depends(get_db),
    _admin: models.User = Depends(get_current_admin),
):
    q = db.query(models.ScreenshotWish)
    if not include_resolved:
        q = q.filter(models.ScreenshotWish.resolved.is_(False))
    return q.order_by(models.ScreenshotWish.count.desc(), models.ScreenshotWish.last_seen.desc()).limit(200).all()


@router.post("/wishes/{wish_id}/resolve", response_model=schemas.ScreenshotWishOut)
def resolve_wish(wish_id: int, resolved: bool = True, db: Session = Depends(get_db),
                 _admin: models.User = Depends(get_current_admin)):
    w = db.query(models.ScreenshotWish).filter_by(id=wish_id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Request not found.")
    w.resolved = resolved
    db.commit()
    db.refresh(w)
    return w


@router.delete("/wishes/{wish_id}")
def delete_wish(wish_id: int, db: Session = Depends(get_db), _admin: models.User = Depends(get_current_admin)):
    w = db.query(models.ScreenshotWish).filter_by(id=wish_id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Request not found.")
    db.delete(w)
    db.commit()
    return {"status": "deleted"}


@router.post("", response_model=schemas.ScreenshotOut)
async def upload_screenshot(
    file: UploadFile = File(...),
    title: str = Form(...),
    application: str = Form(""),
    fields: str = Form(""),
    caption: str = Form(""),
    alt_text: str = Form(""),
    source: str = Form(""),
    rights_confirmed: bool = Form(False),
    wish_id: int | None = Form(None),
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin),
):
    if not rights_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Confirm that you own this screenshot or may use it, and that it shows no private data.",
        )
    if len(title.strip()) < 3:
        raise HTTPException(status_code=400, detail="Give the screenshot a title.")
    if len(caption.strip()) < 10:
        raise HTTPException(status_code=400, detail="Describe what the screenshot shows, so the coach can explain it accurately.")
    raw = await file.read(shots.MAX_BYTES + 1)
    try:
        data, mime, w, h = shots.encode(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row = models.Screenshot(
        title=_clean(title, 200), application=_clean(application, 120), fields=_tags(fields),
        caption=_clean(caption, 1000), alt_text=_clean(alt_text or title, 300), source=_clean(source, 200),
        mime=mime, width=w, height=h, size=len(data), data=data, uploaded_by=admin.id,
    )
    db.add(row)
    if wish_id:
        wish = db.query(models.ScreenshotWish).filter_by(id=wish_id).first()
        if wish:
            wish.resolved = True
    db.commit()
    db.refresh(row)
    return row


@router.put("/{shot_id}", response_model=schemas.ScreenshotOut)
def update_screenshot(
    shot_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    _admin: models.User = Depends(get_current_admin),
):
    row = db.query(models.Screenshot).filter_by(id=shot_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    if "title" in payload and len(str(payload["title"]).strip()) >= 3:
        row.title = _clean(str(payload["title"]), 200)
    for key, limit in (("application", 120), ("caption", 1000), ("alt_text", 300), ("source", 200)):
        if key in payload:
            setattr(row, key, _clean(str(payload[key]), limit))
    if "fields" in payload:
        v = payload["fields"]
        row.fields = _tags(",".join(v) if isinstance(v, list) else str(v))
    if "active" in payload:
        row.active = bool(payload["active"])
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{shot_id}")
def delete_screenshot(shot_id: int, db: Session = Depends(get_db), _admin: models.User = Depends(get_current_admin)):
    row = db.query(models.Screenshot).filter_by(id=shot_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    db.delete(row)
    db.commit()
    return {"status": "deleted"}


@router.get("/{shot_id}/image")
def screenshot_image(
    shot_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    row = db.query(models.Screenshot).filter_by(id=shot_id).first()
    if not row or not row.data or (not row.active and not user.is_admin):
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return Response(
        content=bytes(row.data), media_type=row.mime or "image/webp",
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )
