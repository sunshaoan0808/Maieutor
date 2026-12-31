"""主 provider + 热备 provider 的自动切换包装。

设计约束：
- 只在“真正的请求失败”时切换，且流式场景下必须尚未向调用方吐出任何内容，
  避免把两段不同模型的回答拼在一起。
- 切换后 wrapper 的委托对象整体换成热备，因此 `provider_name` / `model`
  等对外暴露的元数据随之变为真实来源，不会谎报成主 provider。
- 热备 provider 懒加载：主链路正常时零额外查询、零额外连接。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Optional

from app.config import settings

log = logging.getLogger(__name__)


class FailoverAIProvider:
    """把 provider 包成『主 + 热备』，主链路失败时自动切到热备。"""

    def __init__(self, primary: Any, *, db: Any, user_id: int) -> None:
        object.__setattr__(self, "_primary", primary)
        object.__setattr__(self, "_db", db)
        object.__setattr__(self, "_user_id", user_id)
        object.__setattr__(self, "_backup", None)
        object.__setattr__(self, "_backup_looked_up", False)
        object.__setattr__(self, "fallback_used", False)

    # ---- 委托 ----------------------------------------------------------
    def __getattr__(self, item: str) -> Any:
        return getattr(object.__getattribute__(self, "_primary"), item)

    def __setattr__(self, key: str, value: Any) -> None:
        if key.startswith("_") or key == "fallback_used":
            object.__setattr__(self, key, value)
        else:
            setattr(object.__getattribute__(self, "_primary"), key, value)

    # ---- 热备解析 ------------------------------------------------------
    async def _resolve_backup(self) -> Optional[Any]:
        if self._backup_looked_up:
            return self._backup
        object.__setattr__(self, "_backup_looked_up", True)
        names = [n.strip().lower() for n in (settings.AI_FALLBACK_PROVIDERS or "").split(",") if n.strip()]
        primary_name = (getattr(self._primary, "provider_name", "") or "").lower()
        if not names:
            return None
        from app.ai.factory import AIProviderFactory

        for name in names:
            if name == primary_name:
                continue
            try:
                backup = await AIProviderFactory.create_provider(
                    provider_name=name,
                    db=self._db,
                    user_id=self._user_id,
                    allow_fallback=False,
                )
            except Exception as exc:  # 热备不可用不应掩盖主链路的真实错误
                log.warning("热备 AI 提供商 %s 不可用: %s", name, exc)
                continue
            object.__setattr__(self, "_backup", backup)
            return backup
        return None

    @staticmethod
    def _switchable(exc: BaseException) -> bool:
        if isinstance(exc, asyncio.CancelledError):
            return False
        try:
            from fastapi import HTTPException

            if isinstance(exc, HTTPException) and exc.status_code < 500:
                return False
        except Exception:  # pragma: no cover - fastapi 必然存在
            pass
        return True

    async def _switch(self, exc: BaseException) -> Any:
        backup = await self._resolve_backup()
        if backup is None:
            return None
        log.warning(
            "主 AI 提供商 %s 请求失败，自动切换热备 %s：%s",
            getattr(self._primary, "provider_name", "?"),
            getattr(backup, "provider_name", "?"),
            exc,
        )
        object.__setattr__(self, "_primary", backup)
        object.__setattr__(self, "fallback_used", True)
        return backup

    # ---- 被包装的方法 --------------------------------------------------
    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        # 与 base.AIProvider.chat(messages, system_prompt=...) 保持同一签名：
        # 调用方按基类约定传位置参数时，这里归一成关键字再往下传，
        # 既兼容只收关键字的实现，也避免 TypeError 被上层吞成 503。
        if args:
            for name, value in zip(("messages", "system_prompt", "temperature", "reasoning_effort"), args):
                kwargs.setdefault(name, value)
        try:
            return await self._primary.chat(**kwargs)
        except Exception as exc:
            if not self._switchable(exc):
                raise
            backup = await self._switch(exc)
            if backup is None:
                raise
            return await backup.chat(**kwargs)

    async def chat_structured(self, **kwargs: Any) -> Any:
        try:
            return await self._primary.chat_structured(**kwargs)
        except Exception as exc:
            if not self._switchable(exc):
                raise
            backup = await self._switch(exc)
            if backup is None:
                raise
            return await backup.chat_structured(**kwargs)

    async def chat_stream(self, **kwargs: Any) -> AsyncIterator[Any]:
        emitted = False
        try:
            async for part in self._primary.chat_stream(**kwargs):
                emitted = True
                yield part
            return
        except Exception as exc:
            if emitted or not self._switchable(exc):
                raise
            backup = await self._switch(exc)
            if backup is None:
                raise
            async for part in backup.chat_stream(**kwargs):
                yield part

    async def aclose(self) -> None:
        for target in (getattr(self, "_backup", None), object.__getattribute__(self, "_primary")):
            if target is None:
                continue
            try:
                await target.aclose()
            except Exception:
                pass

    async def close_extraction(self) -> None:  # pragma: no cover - 透传
        closer = getattr(self._primary, "close_extraction", None)
        if closer is not None:
            await closer()

    # ---- 用量统计转发 --------------------------------------------------
    def clear_last_usage(self) -> None:
        clearer = getattr(self._primary, "clear_last_usage", None)
        if callable(clearer):
            clearer()

    def get_last_usage(self) -> dict:
        getter = getattr(self._primary, "get_last_usage", None)
        if callable(getter):
            return dict(getter() or {})
        return {}
