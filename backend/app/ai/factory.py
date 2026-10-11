"""AI provider factory.

Provider identity is independent from the wire protocol. Runtime code asks the
factory for an AIProvider; the factory selects a protocol adapter using the
stored api_protocol field.
"""

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import AIProvider
from app.ai.protocol_adapters import (
    ChatCompletionsAdapter,
    GeminiGenerateContentAdapter,
    MessagesAdapter,
    ResponsesAdapter,
)
from app.ai.protocols import (
    CHAT_COMPLETIONS,
    GEMINI_GENERATE_CONTENT,
    MESSAGES,
    RESPONSES,
    normalize_api_protocol,
)
from app.config import settings
from app.utils.provider_credentials import user_provider_key


class AIProviderFactory:
    """Create protocol-specific provider adapters."""

    @staticmethod
    def _resolve_api_protocol(
        api_protocol: Optional[str],
        provider_name: str,
        base_url: str = "",
        model: str = "",
    ) -> str:
        return normalize_api_protocol(
            api_protocol,
            provider_name=provider_name,
            base_url=base_url,
            model=model,
        )

    @staticmethod
    def _resolve_provider_kind(provider_name: str, base_url: str = "", model: str = "") -> str:
        """Backward-compatible helper kept for older tests/callers."""
        protocol = AIProviderFactory._resolve_api_protocol(
            None,
            provider_name,
            base_url,
            model,
        )
        if protocol == MESSAGES:
            return "claude"
        if protocol == GEMINI_GENERATE_CONTENT:
            return "gemini"
        return "openai"

    @staticmethod
    def create_provider_from_settings(
        provider_name: str,
        api_key: str,
        model: str,
        base_url: str = "",
        api_protocol: Optional[str] = None,
        max_context_tokens: Optional[int] = None,
        max_output_tokens: Optional[int] = None,
        input_price_per_million: Optional[float] = None,
        output_price_per_million: Optional[float] = None,
    ) -> AIProvider:
        """Create an adapter from explicit settings.

        api_protocol is authoritative when supplied. Legacy callers that omit
        it still receive conservative protocol inference.
        """
        if not (model or "").strip():
            raise ValueError("请先在 AI 设置中选择模型")
        protocol = AIProviderFactory._resolve_api_protocol(
            api_protocol,
            provider_name,
            base_url,
            model,
        )
        common = dict(
            api_key=api_key,
            model=model,
            max_context_tokens=max_context_tokens,
            max_output_tokens=max_output_tokens,
            input_price_per_million=input_price_per_million,
            output_price_per_million=output_price_per_million,
            provider_name=provider_name,
        )

        if protocol == CHAT_COMPLETIONS:
            return ChatCompletionsAdapter(
                **common,
                base_url=base_url or None,
            )
        if protocol == RESPONSES:
            return ResponsesAdapter(
                **common,
                base_url=base_url or None,
            )
        if protocol == MESSAGES:
            return MessagesAdapter(
                **common,
                base_url=base_url or None,
            )
        if protocol == GEMINI_GENERATE_CONTENT:
            return GeminiGenerateContentAdapter(**common)

        raise ValueError(f"不支持的 API 协议: {protocol}")

    @staticmethod
    async def create_provider(
        provider_name: Optional[str] = None,
        model: Optional[str] = None,
        scenario: Optional[str] = None,
        db: Optional[AsyncSession] = None,
        user_id: Optional[int] = None,
    ) -> AIProvider:
        """Create the effective provider for one runtime request.

        User-scoped requests only use the user's own stored credentials.
        Unscoped internal calls may still use server environment credentials.
        """
        if db is not None and user_id is not None:
            from app.models.ai_settings import AIProviderSetting

            resolved_provider_name = provider_name

            if not resolved_provider_name and scenario:
                from app.models.ai_routing import AIRoutingSetting

                route_query = select(AIRoutingSetting).where(
                    AIRoutingSetting.scenario == scenario,
                    AIRoutingSetting.user_id == user_id,
                )
                route_result = await db.execute(route_query)
                route_row = route_result.scalar_one_or_none()
                if route_row and route_row.provider_name:
                    resolved_provider_name = route_row.provider_name
                if route_row and route_row.model and not model:
                    model = route_row.model

            if resolved_provider_name:
                provider_query = select(AIProviderSetting).where(
                    AIProviderSetting.provider_name == resolved_provider_name.lower(),
                    AIProviderSetting.user_id == user_id,
                )
                result = await db.execute(provider_query)
                row = result.scalar_one_or_none()
            else:
                active_query = select(AIProviderSetting).where(
                    AIProviderSetting.is_active == True,
                    AIProviderSetting.user_id == user_id,
                )
                result = await db.execute(active_query)
                row = result.scalar_one_or_none()

            if row:
                if not row.enabled:
                    raise ValueError(f"{row.display_name or row.provider_name} 已禁用")
                api_key = user_provider_key(row)
                if not api_key:
                    raise ValueError(
                        f"{row.display_name or row.provider_name} 请在 AI 设置中重新填写自己的 API Key"
                    )
                from app.utils.outbound_url import validate_ai_provider_url

                safe_base_url = await validate_ai_provider_url(row.base_url)
                return AIProviderFactory.create_provider_from_settings(
                    provider_name=row.provider_name,
                    api_key=api_key,
                    model=model or row.model,
                    base_url=safe_base_url,
                    api_protocol=getattr(row, "api_protocol", None),
                    max_context_tokens=row.max_context_tokens,
                    max_output_tokens=row.max_output_tokens,
                    input_price_per_million=row.input_price_per_million,
                    output_price_per_million=row.output_price_per_million,
                )

        if user_id is not None:
            raise ValueError("请先在 AI 设置中配置自己的提供商和 API Key")

        if provider_name is None:
            provider_name = settings.DEFAULT_AI_PROVIDER

        provider_name = provider_name.lower()

        if provider_name == "openai":
            if not settings.OPENAI_API_KEY:
                raise ValueError("OpenAI API Key 未配置")
            return AIProviderFactory.create_provider_from_settings(
                provider_name="openai",
                api_key=settings.OPENAI_API_KEY,
                model=model or settings.OPENAI_MODEL,
                base_url=settings.OPENAI_BASE_URL,
                api_protocol=CHAT_COMPLETIONS,
            )

        if provider_name == "claude":
            if not settings.CLAUDE_API_KEY:
                raise ValueError("Claude API Key 未配置")
            return AIProviderFactory.create_provider_from_settings(
                provider_name="claude",
                api_key=settings.CLAUDE_API_KEY,
                model=model or settings.CLAUDE_MODEL,
                base_url=settings.CLAUDE_BASE_URL if hasattr(settings, "CLAUDE_BASE_URL") else "",
                api_protocol=MESSAGES,
            )

        if provider_name == "gemini":
            if not settings.GEMINI_API_KEY:
                raise ValueError("Gemini API Key 未配置")
            return AIProviderFactory.create_provider_from_settings(
                provider_name="gemini",
                api_key=settings.GEMINI_API_KEY,
                model=model or settings.GEMINI_MODEL,
                api_protocol=GEMINI_GENERATE_CONTENT,
            )

        if provider_name == "deepseek":
            if not settings.DEEPSEEK_API_KEY:
                raise ValueError("DeepSeek API Key 未配置")
            return AIProviderFactory.create_provider_from_settings(
                provider_name="deepseek",
                api_key=settings.DEEPSEEK_API_KEY,
                model=model or settings.DEEPSEEK_MODEL,
                base_url=settings.DEEPSEEK_BASE_URL,
                api_protocol=CHAT_COMPLETIONS,
            )

        if provider_name == "qwen":
            if not settings.QWEN_API_KEY:
                raise ValueError("Qwen API Key 未配置")
            return AIProviderFactory.create_provider_from_settings(
                provider_name="qwen",
                api_key=settings.QWEN_API_KEY,
                model=model or settings.QWEN_MODEL,
                base_url=settings.QWEN_BASE_URL,
                api_protocol=CHAT_COMPLETIONS,
            )

        raise ValueError(f"不支持的 AI 提供商: {provider_name}")


async def get_ai_provider(db: AsyncSession = None) -> AIProvider:
    """获取 AI 提供商实例（依赖注入）"""
    return await AIProviderFactory.create_provider(db=db)
