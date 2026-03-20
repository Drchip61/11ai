from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ALLOWED_EMOTION_STRENGTHS = (0.1, 0.3, 0.5, 0.7, 0.9)
_LEGACY_SENTIMENT_TO_STRENGTH = {
    1: 0.1,
    2: 0.3,
    3: 0.5,
    4: 0.7,
    5: 0.9,
}


@dataclass(frozen=True)
class MappedTags:
    voice_emotion: str
    emotion: str
    motion: str
    emotion_strength: float

    @property
    def expression(self) -> str:
        return self.emotion

    @property
    def sentiment(self) -> int:
        return self.sentiment_level

    @property
    def sentiment_level(self) -> int:
        return emotion_strength_to_sentiment_level(self.emotion_strength)


def emotion_strength_to_sentiment_level(strength: float) -> int:
    if strength <= 0.1:
        return 1
    if strength <= 0.3:
        return 2
    if strength <= 0.5:
        return 3
    if strength <= 0.7:
        return 4
    return 5


def normalize_emotion_strength(
    raw: float | int | None,
    default: float = 0.3,
) -> float:
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value > 1.0:
        value = _LEGACY_SENTIMENT_TO_STRENGTH.get(int(round(value)), default)
    return min(_ALLOWED_EMOTION_STRENGTHS, key=lambda candidate: abs(candidate - value))


class TagMapper:
    """Loads the tag mapping config and resolves raw LLM tag values
    to the closest predefined asset ids via exact-then-keyword matching."""

    def __init__(self, mapping_path: Path | str) -> None:
        with open(mapping_path, encoding="utf-8-sig") as fh:
            data: dict[str, Any] = json.load(fh)

        self._voice_emotions: list[dict[str, Any]] = (
            data.get("voice_emotions") or data.get("emotions") or data.get("expressions") or []
        )
        self._emotions: list[dict[str, Any]] = data.get("emotions") or data.get("motions") or []
        self._motions: list[dict[str, Any]] = data.get("motions") or []
        defaults = data["defaults"]
        self._defaults: dict[str, Any] = {
            "voice_emotion": defaults.get("voice_emotion") or defaults.get("emotion") or defaults.get("expression"),
            "emotion": defaults.get("emotion") or defaults.get("expression"),
            "motion": defaults["motion"],
            "emotion_strength": normalize_emotion_strength(
                defaults.get("emotion_strength", defaults.get("sentiment")),
            ),
        }

        self._voice_emotion_ids: set[str] = {e["id"] for e in self._voice_emotions}
        self._emotion_ids: set[str] = {e["id"] for e in self._emotions}
        self._motion_ids: set[str] = {m["id"] for m in self._motions}

    def map(
        self,
        *,
        voice_emotion: str | None = None,
        emotion: str | None = None,
        motion: str | None,
        emotion_strength: float | int | None = None,
        expression: str | None = None,
        sentiment: float | int | None = None,
    ) -> MappedTags:
        return MappedTags(
            voice_emotion=self._resolve_voice_emotion(
                voice_emotion if voice_emotion is not None else expression,
            ),
            emotion=self._resolve_emotion(emotion),
            motion=self._resolve_motion(motion),
            emotion_strength=normalize_emotion_strength(
                emotion_strength if emotion_strength is not None else sentiment,
                default=self._defaults.get("emotion_strength", 0.3),
            ),
        )

    def _resolve_voice_emotion(self, raw: str | None) -> str:
        if raw is None:
            return self._defaults["voice_emotion"]
        if raw in self._voice_emotion_ids:
            return raw
        best = self._keyword_match(raw, self._voice_emotions)
        if best is not None:
            return best
        logger.debug("Voice emotion tag '%s' unmatched, using default", raw)
        return self._defaults["voice_emotion"]

    def _resolve_emotion(self, raw: str | None) -> str:
        if raw is None:
            return self._defaults["emotion"]
        if raw in self._emotion_ids:
            return raw
        best = self._keyword_match(raw, self._emotions)
        if best is not None:
            return best
        logger.debug("Emotion tag '%s' unmatched, using default", raw)
        return self._defaults["emotion"]

    def _resolve_motion(self, raw: str | None) -> str:
        if raw is None:
            return self._defaults["motion"]
        if raw in self._motion_ids:
            return raw
        best = self._keyword_match(raw, self._motions)
        if best is not None:
            return best
        logger.debug("Motion tag '%s' unmatched, using default", raw)
        return self._defaults["motion"]

    @staticmethod
    def _keyword_match(raw: str, entries: list[dict[str, Any]]) -> str | None:
        """Return the entry id whose keywords have the most overlap with *raw*.
        Ties are broken by entry order (first wins)."""
        best_id: str | None = None
        best_score = 0
        raw_lower = raw.lower()
        for entry in entries:
            score = 0
            if entry["id"].lower() in raw_lower or raw_lower in entry["id"].lower():
                score += 3
            keywords = list(entry.get("keywords", [])) + list(entry.get("aliases", []))
            for kw in keywords:
                kw_lower = str(kw).lower()
                if kw_lower in raw_lower or raw_lower in kw_lower:
                    score += 1
            if entry.get("desc") and raw_lower in entry["desc"].lower():
                score += 1
            if score > best_score:
                best_score = score
                best_id = entry["id"]
        return best_id if best_score > 0 else None

