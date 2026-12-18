"""Import only voice fields. Preview is opt-in, bounded, synthetic, and signed."""
from __future__ import annotations
import asyncio
import base64
import hashlib
import hmac
import json
import time
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo
from sqlalchemy import select
from fastapi import HTTPException
from app.config import settings
from app.models.coach import CoachPreference
from app.models.coach_persona import CoachPersona
from app.models.coach_persona_preview import CoachPersonaPreviewUsage
from app.services.coach_redline_service import sanitize_persona_text, guard_generated_copy, RULE_VERSION
from app.services.coach_persona_service import COACH_SAFETY_RULES, render_persona_block, DEFAULT_PERSONA_ID

_FIELDS = ("name", "description", "personality", "scenario", "first_mes", "mes_example")


def check_persona_card(text: str, name: str = "") -> dict:
    if not isinstance(text, str) or len(text) > 4000:
        raise ValueError("人格卡最多 4000 字符")
    if not text.strip():
        raise ValueError("人格卡不能为空")
    if len(name) > 100:
        raise ValueError("名称最多 100 字符")
    if text.lstrip().startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise ValueError("JSON 角色卡格式不正确") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON 角色卡格式不正确")
        data = payload.get("data") if payload.get("spec") == "chara_card_v2" else payload
        if not isinstance(data, dict) or any(key in data and not isinstance(data[key], str) for key in _FIELDS):
            raise ValueError("角色卡字段必须是文本")
        fields = {key: data.get(key, "") for key in _FIELDS}
        fields["name"] = name.strip() or fields["name"]
    else:
        fields = dict.fromkeys(_FIELDS, "")
        fields.update(name=name.strip(), description=text)
    checked = check_persona_fields(fields)
    checked["character_count"] = len(text)
    return checked


def check_persona_fields(fields: dict) -> dict:
    fields = {key: str(fields.get(key) or "") for key in _FIELDS}
    if len(fields["name"]) > 100:
        raise ValueError("名称最多 100 字符")
    removed, retained, clean = [], 0, {}
    for key, value in fields.items():
        checked = sanitize_persona_text(value)
        clean[key] = checked["text"]
        removed.extend({**item, "field": key} for item in checked["removed"])
        if key != "name":
            retained += checked["retained_sentences"]
    clean["name"] = clean["name"] or "导入人格"
    usable = sum(len(value) for key, value in clean.items() if key != "name")
    fingerprint = hashlib.sha256(json.dumps([RULE_VERSION, clean], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"name": clean["name"], "fields": clean, "removed": removed,
            "retained_sentences": retained, "character_count": sum(len(value) for value in fields.values()), "usable_characters": usable,
            "valid": usable >= 20, "rule_version": RULE_VERSION, "fingerprint": fingerprint,
            "first_mes": clean["first_mes"][:120]}


def imported_card(checked: dict, examples: dict | None = None) -> dict:
    fields = checked["fields"]
    greeting = (examples or {}).get("greeting") or fields["first_mes"][:120]
    voice = {"name": checked["name"], "intro": (fields["description"] or fields["personality"])[:150],
        "identity": "\n".join([fields["description"], fields["scenario"]]).strip(),
        "self_address": "", "user_address": "", "tones": [fields["personality"], fields["mes_example"]],
        "examples": [], "greeting": greeting,
        "sample": greeting[:40]}
    if examples:
        voice["examples"] = [
            {"user": "你好 / Hello", "assistant": examples["greeting"], "reference_only": True},
            {"user": "示例：递归，2 张到期卡 / Sample: recursion, 2 due cards",
             "assistant": examples["review"], "reference_only": True}]
    return {"locales": {"zh-CN": voice, "en-US": deepcopy(voice)},
            "check_report": {key: checked[key] for key in ("removed", "retained_sentences", "rule_version")},
            "import_fields": fields}


def _token(user_id: int, fingerprint: str, examples: dict) -> str:
    raw = json.dumps({"uid": user_id, "fp": fingerprint, "examples": examples, "at": int(time.time())},
                     ensure_ascii=False, separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    signature = hmac.new(settings.SECRET_KEY.encode(), ("persona-preview:" + encoded).encode(), hashlib.sha256).hexdigest()
    return encoded + "." + signature


def verified_preview(token: str | None, user_id: int, fingerprint: str) -> dict | None:
    if not token:
        return None
    try:
        if len(token) > 12000:
            raise ValueError()
        encoded, signature = token.split(".")
        expected = hmac.new(settings.SECRET_KEY.encode(), ("persona-preview:" + encoded).encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        age = time.time() - data["at"]
        if data["uid"] != user_id or data["fp"] != fingerprint or not 0 <= age <= 43200:
            raise ValueError()
        examples = data["examples"]
        if set(examples) != {"greeting", "review"}:
            raise ValueError()
        for value in examples.values():
            if not isinstance(value, str) or not 1 <= len(value) <= 600 or guard_generated_copy(value, "")[1]:
                raise ValueError()
        return examples
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("预览已失效，请重新预览或跳过预览") from exc


async def reserve_preview(db, user_id: int, fingerprint: str):
    zone = await db.scalar(select(CoachPreference.time_zone).where(CoachPreference.user_id == user_id))
    try:
        today = datetime.now(timezone.utc).astimezone(ZoneInfo(zone or "UTC")).date()
    except (ValueError, KeyError):
        today = datetime.now(timezone.utc).date()
    if db.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        from sqlalchemy.dialects.postgresql import insert
    try:
        async with db.begin_nested():
            for key, cap in (("*", 30), (fingerprint, 10)):
                statement = insert(CoachPersonaPreviewUsage).values(
                    user_id=user_id, local_date=today, fingerprint=key, calls=1)
                statement = statement.on_conflict_do_update(
                    index_elements=["user_id", "local_date", "fingerprint"],
                    set_={"calls": CoachPersonaPreviewUsage.calls + 1},
                    where=CoachPersonaPreviewUsage.calls < cap).returning(CoachPersonaPreviewUsage.calls)
                if (await db.execute(statement)).scalar_one_or_none() is None:
                    raise HTTPException(429, "今天的预览次数已用完，可以跳过预览并保存")
        await db.commit()  # Before external calls; failures/disconnects also count.
    except Exception:
        # The nested transaction already rolled back both counters.
        # Let the request transaction owner handle any outer failure.
        raise


async def preview_persona(db, user_id: int, checked: dict, *, use_ai: bool, locale: str) -> dict:
    fallback = {"status": "skipped", "first_mes": checked["first_mes"], "examples": None, "preview_token": None}
    if not checked["valid"]:
        raise ValueError("检查后剩下的可用设定少于 20 字")
    if not use_ai:
        return fallback
    from app.ai.base import close_provider_safely
    from app.ai.factory import AIProviderFactory
    from app.services.silent_ai_policy import silent_output_budget
    try:
        provider = await AIProviderFactory.create_provider(db=db, user_id=user_id, scenario="chat")
    except ValueError:
        return fallback
    try:
        await reserve_preview(db, user_id, checked["fingerprint"])
        from app.routers.chat import COACH_SYSTEM_PROMPT
        effective_limit, effort = silent_output_budget(
            provider, base_max_tokens=512, reasoning_max_tokens=2000,
        )
        provider.max_output_tokens = effective_limit
        prompt = COACH_SAFETY_RULES + "\n" + COACH_SYSTEM_PROMPT + "\nSynthetic examples only. Do not read learner records or call tools. "
        prompt += "Return one JSON object with string keys greeting and review. Each is at most 120 characters. "
        prompt += "Use " + ("English." if locale == "en-US" else "Chinese.")
        prompt += "\n" + render_persona_block({"card": imported_card(checked)}, locale=locale)
        chat_kwargs: dict = {"system_prompt": prompt, "temperature": 0.6}
        if effort is not None:
            chat_kwargs["reasoning_effort"] = effort
        output = await asyncio.wait_for(provider.chat(
            [{"role": "user", "content": "演示打招呼和提醒复习。仅用虚构示例：概念递归，2 张到期卡。"}],
            **chat_kwargs), timeout=20)
        raw = output.strip()
        if raw.startswith(chr(96) * 3) and raw.endswith(chr(96) * 3):
            raw = raw[raw.find("\n") + 1:-3].strip()
        examples = json.loads(raw)
        if not isinstance(examples, dict) or set(examples) != {"greeting", "review"}:
            raise ValueError()
        if any(not isinstance(value, str) or not 1 <= len(value) <= 600 for value in examples.values()):
            raise ValueError()
        if any(guard_generated_copy(value, "")[1] for value in examples.values()):
            return {**fallback, "status": "rejected"}
        return {"status": "ready", "first_mes": checked["first_mes"], "examples": examples,
                "preview_token": _token(user_id, checked["fingerprint"], examples)}
    except (asyncio.TimeoutError, ValueError, TypeError):
        return fallback
    except Exception:
        return fallback  # Never expose provider exceptions/credentials.
    finally:
        await close_provider_safely(provider)


async def owned_persona(db, user_id: int, persona_id: str) -> CoachPersona:
    row = await db.scalar(select(CoachPersona).where(CoachPersona.id == persona_id,
        CoachPersona.user_id == user_id, CoachPersona.source.in_(["imported", "custom"])))
    if row is None:
        raise HTTPException(404, "人格不存在")
    return row


async def save_persona(db, user_id: int, checked: dict, *, activate=False, preview_token=None):
    if not checked["valid"]:
        raise ValueError("检查后剩下的可用设定少于 20 字")
    examples = verified_preview(preview_token, user_id, checked["fingerprint"])
    row = CoachPersona(id="cp_" + uuid4().hex, user_id=user_id, name=checked["name"],
        source="imported", card=imported_card(checked, examples))
    db.add(row)
    await db.flush()
    if activate:
        from app.services.coach_preference_service import update_coach_preferences
        await update_coach_preferences(db, user_id, {"persona_id": row.id})
    return {"id": row.id, "name": row.name, "active": activate}


async def delete_persona(db, user_id: int, persona_id: str):
    row = await owned_persona(db, user_id, persona_id)
    pref = await db.get(CoachPreference, user_id)
    if pref is not None and pref.persona_id == row.id:
        pref.persona_id = DEFAULT_PERSONA_ID
        from app.services.coach_persona_service import ensure_preset_personas
        await ensure_preset_personas(db)
        await db.flush()
    await db.delete(row)
    await db.flush()
