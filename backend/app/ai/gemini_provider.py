"""Google Gemini 提供商实现。"""
from typing import AsyncIterator, Dict, List, Optional

from google import genai
from google.genai import types

from app.ai.base import AIProvider
from app.ai.codecs.gemini import gemini_content_parts, gemini_usage
from app.ai.protocols import GEMINI_GENERATE_CONTENT, gemini_api_root
from app.ai.request_params import request_parameters, request_with_parameter_retry, stream_with_parameter_retry
from app.ai.tool_compat import capability_scope
from app.utils.async_cleanup import close_stream
from app.utils.outbound_transport import create_ai_http_transport


class GeminiProvider(AIProvider):
    """Google Gemini 提供商，基于新版 google-genai SDK。"""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash",
        max_context_tokens: Optional[int] = None,
        max_output_tokens: Optional[int] = None,
        input_price_per_million: Optional[float] = None,
        output_price_per_million: Optional[float] = None,
        provider_name: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        super().__init__(
            api_key,
            model,
            max_context_tokens=max_context_tokens,
            max_output_tokens=max_output_tokens,
            input_price_per_million=input_price_per_million,
            output_price_per_million=output_price_per_million,
            provider_name=provider_name,
        )
        self.base_url = gemini_api_root(base_url)
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                base_url=self.base_url,
                api_version="",
                async_client_args={
                    "transport": create_ai_http_transport(),
                    "trust_env": False,
                    "follow_redirects": False,
                },
            ),
        )

    def configure_extraction(self, max_output_tokens: int) -> None:
        """Use one HTTP attempt for extraction-only non-streaming requests."""
        super().configure_extraction(max_output_tokens)
        try:
            retry_options = types.HttpRetryOptions(attempts=1)
            http_options = types.HttpOptions(retry_options=retry_options)
        except (AttributeError, TypeError, ValueError) as exc:
            raise RuntimeError(
                "Installed google-genai SDK does not support per-request retry control"
            ) from exc
        if (
            getattr(http_options, "retry_options", None) is None
            or getattr(http_options.retry_options, "attempts", None) != 1
        ):
            raise RuntimeError(
                "Installed google-genai SDK does not support per-request retry control"
            )
        self._extraction_http_options = http_options

    async def close_extraction(self) -> None:
        """Close the async Gemini client used by this extraction run."""
        await self.client.aio.aclose()

    async def aclose(self) -> None:
        client = getattr(self, "client", None)
        try:
            await self._close_resource(getattr(client, "aio", None), "aclose", "close")
        finally:
            await self._close_resource(client, "close", "aclose")

    def _chat_config(self, system_prompt: str, temperature: float, params=None,
                     reasoning_effort: str | None = None):
        config_kwargs = {
            "system_instruction": system_prompt,
            "automatic_function_calling": {"disable": True},
            **(params if params is not None else request_parameters(
                GEMINI_GENERATE_CONTENT, self.model, temperature, self.max_output_tokens,
                base_url=capability_scope(self), reasoning_effort=reasoning_effort,
            )),
        }
        if hasattr(self, "_extraction_http_options"):
            config_kwargs["http_options"] = self._extraction_http_options
        return types.GenerateContentConfig(**config_kwargs)

    def _convert_messages(self, messages: List[Dict[str, str]]) -> list[types.Content]:
        conversation = []
        for msg in messages:
            role = "model" if msg.get("role") == "assistant" else "user"
            parts = gemini_content_parts(msg.get('content', ''))
            if parts:
                conversation.append(types.Content(role=role, parts=parts))
        return conversation

    async def chat(
        self,
        messages: List[Dict[str, str]],
        system_prompt: str = None,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """同步对话。"""
        self.clear_last_usage()
        effective_max_tokens = (
            min(self.max_output_tokens, int(max_tokens))
            if isinstance(max_tokens, int) and max_tokens > 0
            else self.max_output_tokens
        )
        async def _send(params):
            return await self.client.aio.models.generate_content(
                model=self.model,
                contents=self._convert_messages(messages),
                config=self._chat_config(system_prompt, temperature, params),
            )
        response = await request_with_parameter_retry(
            GEMINI_GENERATE_CONTENT, self.model, self.base_url,
            temperature, effective_max_tokens, _send,
            on_error=self.observe_request_error,
            reasoning_effort=reasoning_effort,
        )
        self.last_response_truncated = self._is_truncated(response)
        self.record_last_usage(**gemini_usage(getattr(response, "usage_metadata", None)))
        return response.text or ""

    @staticmethod
    def _is_truncated(response) -> bool:
        candidates = getattr(response, "candidates", None) or []
        reason = getattr(candidates[0], "finish_reason", None) if candidates else None
        return bool(reason is not None and "MAX_TOKENS" in str(reason).upper())

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        system_prompt: str = None,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[str]:
        """流式对话。"""
        self.clear_last_usage()

        async def _chunks(params):
            stream = await self.client.aio.models.generate_content_stream(
                model=self.model,
                contents=self._convert_messages(messages),
                config=self._chat_config(system_prompt, temperature, params),
            )
            try:
                async for chunk in stream:
                    yield chunk
            finally:
                await close_stream(stream)

        async for chunk in stream_with_parameter_retry(
            GEMINI_GENERATE_CONTENT, self.model, self.base_url,
            temperature, self.max_output_tokens, _chunks,
            on_error=self.observe_request_error,
            reasoning_effort=reasoning_effort,
        ):
            if self._is_truncated(chunk):
                self.last_response_truncated = True
            if usage := getattr(chunk, "usage_metadata", None):
                self.record_last_usage(**gemini_usage(usage))
            if chunk.text:
                yield chunk.text
