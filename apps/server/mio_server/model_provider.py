from __future__ import annotations

import logging
from dataclasses import dataclass

from .config import Settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AsyncTextModelClient:
    model: object

    async def ainvoke(self, prompt: str) -> str:
        result = await self.model.ainvoke(prompt)
        if hasattr(result, "content"):
            return str(result.content)
        return str(result)


class ModelProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def create_speaker_client(self) -> AsyncTextModelClient | None:
        return self._create_client(
            provider=self.settings.speaker_provider,
            model_name=self.settings.speaker_model,
            temperature=0.35,
        )

    def create_small_model_client(self) -> AsyncTextModelClient | None:
        return self._create_client(
            provider=self.settings.small_model_provider,
            model_name=self.settings.small_model,
            temperature=0.1,
        )

    def _create_client(
        self,
        *,
        provider: str,
        model_name: str,
        temperature: float,
    ) -> AsyncTextModelClient | None:
        provider_name = provider.lower().strip()
        if provider_name in {"", "stub", "none", "heuristic"} or not self.settings.use_live_models:
            return None

        if provider_name == "openai":
            if not self.settings.openai_api_key:
                logger.warning("OPENAI_API_KEY missing, fallback to heuristic runtime")
                return None
            try:
                from langchain_openai import ChatOpenAI

                model = ChatOpenAI(
                    model=model_name,
                    api_key=self.settings.openai_api_key,
                    temperature=temperature,
                    base_url=self.settings.openai_base_url,
                )
                return AsyncTextModelClient(model=model)
            except Exception as error:  # pragma: no cover - optional provider failure
                logger.warning("OpenAI model init failed, fallback to heuristic runtime: %s", error)
                return None

        if provider_name == "anthropic":
            if not self.settings.anthropic_api_key:
                logger.warning("ANTHROPIC_API_KEY missing, fallback to heuristic runtime")
                return None
            try:
                from langchain_anthropic import ChatAnthropic

                model = ChatAnthropic(
                    model=model_name,
                    api_key=self.settings.anthropic_api_key,
                    temperature=temperature,
                )
                return AsyncTextModelClient(model=model)
            except Exception as error:  # pragma: no cover - optional provider failure
                logger.warning("Anthropic model init failed, fallback to heuristic runtime: %s", error)
                return None

        logger.warning("Unsupported provider %s, fallback to heuristic runtime", provider_name)
        return None

    def create_translator_client(self) -> AsyncTextModelClient | None:
        """Create a local Qwen translator client via vLLM's OpenAI-compatible API."""
        if not self.settings.translator_enabled:
            return None
        try:
            from langchain_openai import ChatOpenAI

            model = ChatOpenAI(
                model=self.settings.translator_model,
                api_key="not-needed",
                base_url=self.settings.translator_base_url,
                temperature=0.3,
            )
            return AsyncTextModelClient(model=model)
        except Exception as error:  # pragma: no cover
            logger.warning("Translator model init failed: %s", error)
            return None
