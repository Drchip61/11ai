from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model_provider import AsyncTextModelClient

logger = logging.getLogger(__name__)

_TRANSLATE_JA_SINGLE = (
    "/no_think\n"
    "你是中日翻译器。将以下中文翻译成自然的日语口语。"
    "保持说话者的语气和情感。只输出日语译文，不要任何解释、说明或思考过程。\n\n{text}"
)

_TRANSLATE_JA_BATCH = (
    "/no_think\n"
    "你是中日翻译器。将以下中文句子逐行翻译成自然的日语口语。"
    "保持说话者的语气和情感。保持原始编号和行数，每行只输出日语译文，不要解释或思考过程。\n\n{lines}"
)

_TRANSLATE_EN_SINGLE = (
    "/no_think\n"
    "You are a Chinese to English translator. Translate the following Chinese into natural spoken English. "
    "Only output the translation, with no explanation or reasoning.\n\n{text}"
)

_TRANSLATE_EN_BATCH = (
    "/no_think\n"
    "You are a Chinese to English translator. Translate the following Chinese lines into natural spoken English. "
    "Preserve the original numbering and line count. Only output the translated lines, with no explanation or reasoning.\n\n{lines}"
)

_NUMBERED_PREFIX_RE = re.compile(r"^(?:\d+[\.\、\)\]\s]+|[-*]\s+)")


class TranslatorService:
    """Local-model translator that converts Chinese text to Japanese/English.

    Uses a Qwen3-8B (or compatible) model served via vLLM's OpenAI-compatible
    endpoint.  When *model_client* is ``None`` the service degrades gracefully
    and ``translate_batch`` returns the original texts unchanged.
    """

    def __init__(
        self,
        model_client: AsyncTextModelClient | None,
        *,
        enabled: bool = True,
    ) -> None:
        self._client = model_client if enabled else None

    @property
    def available(self) -> bool:
        return self._client is not None

    async def translate_batch(
        self,
        texts: list[str],
        lang: str = "ja",
    ) -> tuple[list[str], bool]:
        """Translate *texts* from Chinese into *lang*.

        Returns ``(translated_texts, success)``.  On failure the original
        *texts* are returned with ``success=False``.
        """
        if not texts:
            return [], True
        if self._client is None:
            return texts, False

        if lang == "en":
            tpl_single, tpl_batch = _TRANSLATE_EN_SINGLE, _TRANSLATE_EN_BATCH
        else:
            tpl_single, tpl_batch = _TRANSLATE_JA_SINGLE, _TRANSLATE_JA_BATCH

        if len(texts) == 1:
            prompt = tpl_single.format(text=texts[0])
        else:
            numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
            prompt = tpl_batch.format(lines=numbered)

        try:
            raw = await self._client.ainvoke(prompt)
            translated = self._parse_translation(raw, len(texts))
            logger.info("翻译完成 [%s]: %s → %s", lang, texts, translated)
            return translated, True
        except Exception as exc:
            logger.error("翻译失败 [%s]，降级为中文: %s", lang, exc)
            return texts, False

    @staticmethod
    def _parse_translation(raw: str, expected: int) -> list[str]:
        """Extract per-line translations from model output."""
        if expected == 1:
            cleaned = _NUMBERED_PREFIX_RE.sub("", raw.strip()).strip()
            return [cleaned]

        lines: list[str] = []
        for line in raw.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            cleaned = _NUMBERED_PREFIX_RE.sub("", line).strip()
            if cleaned:
                lines.append(cleaned)

        if len(lines) == expected:
            return lines
        if len(lines) > expected:
            return lines[:expected]
        while len(lines) < expected:
            lines.append("")
        return lines
