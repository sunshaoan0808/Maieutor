"""Account-owned persona import lifecycle. Static routes precede persona IDs."""
from copy import deepcopy
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.database import get_db
from app.i18n import request_locale
from app.models.user import User
from app.utils.utc import to_utc_iso
from app.services import coach_persona_import_service as service
from app.services import coach_persona_quote_service as quote_service
from app.services.coach_redline_service import sanitize_persona_text

router = APIRouter(prefix="/personas")


class TemplateInstallInput(BaseModel):
    user_address: str | None = Field(None, max_length=24)
    activate: bool = True
    sync_orb: bool = True


class QuoteItemInput(BaseModel):
    content: str = Field(..., min_length=4, max_length=400)
    source: str | None = Field(None, max_length=120)
    scene: str = Field("general", max_length=32)
    origin: str = Field("custom", max_length=20)


class QuoteBatchInput(BaseModel):
    items: list[QuoteItemInput] = Field(..., min_length=1, max_length=40)


class QuoteDiscoverInput(BaseModel):
    query: str | None = Field(None, max_length=200)
    limit: int = Field(6, ge=1, le=12)

class CardInput(BaseModel):
    name: str = Field("", max_length=100)
    text: str = Field(..., max_length=4000)

class PreviewInput(CardInput):
    use_ai: bool = True

class SaveInput(CardInput):
    activate: bool = False
    preview_token: str | None = Field(None, max_length=12000)

class RenameInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)

def check(body):
    try:
        return service.check_persona_card(body.text, body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.get("/templates")
async def get_templates(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await quote_service.list_persona_templates(db, user.id)


@router.post("/templates/{template_id}/install")
async def install_template(
    template_id: str,
    body: TemplateInstallInput,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await quote_service.install_persona_template(
        db,
        user.id,
        template_id,
        user_address=body.user_address,
        activate=body.activate,
        sync_orb=body.sync_orb,
    )


@router.post("/check")
async def check_card(body: CardInput, user: User = Depends(get_current_user)):
    return check(body)

@router.post("/preview")
async def preview(body: PreviewInput, request: Request, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_user)):
    try:
        return await service.preview_persona(db, user.id, check(body), use_ai=body.use_ai, locale=request_locale(request))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.post("")
async def save(body: SaveInput, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        return await service.save_persona(db, user.id, check(body), activate=body.activate, preview_token=body.preview_token)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.get("/{persona_id}")
async def detail(persona_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    row = await service.owned_persona(db, user.id, persona_id)
    return {"id": row.id, "name": row.name, "fields": row.card.get("import_fields") or {},
            "check_report": row.card.get("check_report") or {}, "created_at": to_utc_iso(row.created_at)}

@router.patch("/{persona_id}")
async def rename(persona_id: str, body: RenameInput, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_user)):
    row = await service.owned_persona(db, user.id, persona_id)
    name = body.name.strip()
    checked = sanitize_persona_text(name)
    if not name or checked["removed"]:
        raise HTTPException(422, "名称包含不合适的内容，请修改")
    card = deepcopy(row.card)
    for voice in card.get("locales", {}).values():
        voice["name"] = name
    card.setdefault("import_fields", {})["name"] = name
    row.name, row.card = name, card
    await db.flush()
    return {"id": row.id, "name": row.name}

@router.post("/{persona_id}/preview")
async def preview_existing(persona_id: str, request: Request, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    row = await service.owned_persona(db, user.id, persona_id)
    checked = service.check_persona_fields(row.card.get("import_fields") or {"name": row.name})
    result = await service.preview_persona(db, user.id, checked, use_ai=True, locale=request_locale(request))
    if result["status"] == "ready":
        report = deepcopy(row.card.get("check_report") or {})
        row.card = {**service.imported_card(checked, result["examples"]), "check_report": report}
        await db.flush()
    return result

@router.get("/{persona_id}/quotes")
async def list_quotes(
    persona_id: str,
    scene: str | None = None,
    query: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await quote_service.list_persona_quotes(db, user.id, persona_id, scene=scene, query=query)


@router.post("/{persona_id}/quotes")
async def add_quotes(
    persona_id: str,
    body: QuoteBatchInput,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await quote_service.add_persona_quotes(
        db, user.id, persona_id, [item.model_dump() for item in body.items]
    )


@router.post("/{persona_id}/quotes/discover")
async def discover_quotes(
    persona_id: str,
    body: QuoteDiscoverInput,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await quote_service.discover_persona_quotes(
        db, user.id, persona_id, query=body.query, limit=body.limit
    )


@router.delete("/{persona_id}/quotes/{quote_id}")
async def delete_quote(
    persona_id: str,
    quote_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await quote_service.delete_persona_quote(db, user.id, persona_id, quote_id)
    return {"deleted": True}


@router.delete("/{persona_id}")
async def delete(persona_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await service.delete_persona(db, user.id, persona_id)
    return {"deleted": True}
