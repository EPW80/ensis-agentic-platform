"""LLM Provider abstraction: Azure OpenAI (production) + Deterministic Local (offline/dev)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from src.config import Settings
from src.observability.telemetry import get_logger

logger = get_logger("ensis.llm")


@dataclass
class LLMResponse:
    content: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    fallback_reason: str | None = None


def _is_retryable(exc: Exception) -> bool:
    import openai

    if isinstance(exc, (openai.APIConnectionError, TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


class LLMProvider:
    """Unified async LLM interface with retry/backoff and Azure OpenAI integration."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._azure_client: Any = None
        if settings.azure_openai_configured:
            from openai import AsyncAzureOpenAI

            self._azure_client = AsyncAzureOpenAI(
                azure_endpoint=settings.azure_openai_endpoint,
                api_key=settings.azure_openai_api_key,
                api_version=settings.azure_openai_api_version,
                timeout=15,
                max_retries=0,
            )

    @property
    def provider_name(self) -> str:
        return "azure_openai" if self._azure_client is not None else "local_deterministic"

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 600,
    ) -> LLMResponse:
        if self._azure_client is not None:
            try:
                return await self._call_azure_with_retry(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except RuntimeError as exc:
                logger.error(
                    "Azure OpenAI unavailable, using local fallback",
                    extra={"structured": {"error": str(exc)}},
                )
                fallback = self._local_synthesis(system_prompt=system_prompt, user_prompt=user_prompt)
                fallback.fallback_reason = "Azure OpenAI was unavailable; used the local fallback."
                return fallback
        return self._local_synthesis(system_prompt=system_prompt, user_prompt=user_prompt)

    async def _call_azure_with_retry(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        retries: int = 3,
    ) -> LLMResponse:
        delay = 0.5
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                resp = await self._azure_client.chat.completions.create(
                    model=self.settings.azure_openai_deployment,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                usage = getattr(resp, "usage", None)
                return LLMResponse(
                    content=resp.choices[0].message.content or "",
                    provider="azure_openai",
                    model=self.settings.azure_openai_deployment,
                    prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                    completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
                )
            except Exception as exc:
                last_err = exc
                if not _is_retryable(exc):
                    raise RuntimeError(f"Azure OpenAI failed: {exc}") from exc
                logger.warning(
                    "Azure OpenAI call failed, retrying",
                    extra={"structured": {"attempt": attempt, "error": str(exc)}},
                )
                if attempt < retries:
                    await asyncio.sleep(delay)
                    delay *= 2
        raise RuntimeError(f"Azure OpenAI failed after {retries} attempts: {last_err}") from last_err

    def _local_synthesis(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        """Grounded deterministic synthesis used when Azure OpenAI credentials are unset."""
        lines = [line.strip() for line in user_prompt.splitlines() if line.strip()]
        prompt_tokens = max(1, len((system_prompt + " " + user_prompt).split()))
        summary_lines = [line for line in lines if not line.startswith("User Question:")]
        synthesized = "\n".join(summary_lines[:10])
        completion_tokens = max(1, len(synthesized.split()))
        return LLMResponse(
            content=synthesized,
            provider="local_deterministic",
            model="local-grounded-synthesizer-v1",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
