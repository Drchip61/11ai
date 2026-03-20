from __future__ import annotations

import re
from dataclasses import dataclass

_TAG_RE = re.compile(r"\[([A-Za-z_\-\u4e00-\u9fff]+)[:：]\s*([^\]]+)\]")
_ALL_TAGS_RE = re.compile(
    r"\[(?:voice_emotion|voice-emotion|voiceemotion|emotion|expression|motion|body_motion|body-motion|action|emotion_strength|emotion-strength|情感强度|情感|sentiment|表情|动作)[:：][^\]]*\]",
    flags=re.I,
)

_LEGACY_SENTIMENT_TO_STRENGTH = {
    1: 0.1,
    2: 0.3,
    3: 0.5,
    4: 0.7,
    5: 0.9,
}

_VOICE_EMOTION_KEYS = {"voice_emotion", "voiceemotion", "voice"}
_EMOTION_KEYS = {"emotion", "expression", "facial_emotion", "facialemotion"}
_MOTION_KEYS = {"motion", "body_motion", "bodymotion", "action"}
_LEGACY_VOICE_KEYS = {"表情"}
_LEGACY_EMOTION_KEYS = {"动作"}
_STRENGTH_KEYS = {"emotion_strength", "emotionstrength", "sentiment", "情感", "情感强度"}


@dataclass(frozen=True)
class ParsedTags:
    voice_emotion: str | None
    emotion: str | None
    motion: str | None
    emotion_strength: float | None
    clean_text: str

    @property
    def expression(self) -> str | None:
        return self.emotion

    @property
    def sentiment(self) -> int | None:
        if self.emotion_strength is None:
            return None
        if self.emotion_strength <= 0.1:
            return 1
        if self.emotion_strength <= 0.3:
            return 2
        if self.emotion_strength <= 0.5:
            return 3
        if self.emotion_strength <= 0.7:
            return 4
        return 5


def _normalize_label(raw: str) -> str:
    return raw.strip().lower().replace("-", "_")


def _parse_emotion_strength(raw: str) -> float | None:
    try:
        value = float(raw)
    except ValueError:
        return None
    if value > 1.0:
        return _LEGACY_SENTIMENT_TO_STRENGTH.get(int(round(value)))
    return value


def parse_tags(raw_text: str) -> ParsedTags:
    """Extract legacy or new inline tags and return the cleaned text.

    Supported examples:
      [voice_emotion:joy][emotion:smile][motion:nod][emotion_strength:0.5]
      [emotion:joy][motion:smile][emotion_strength:0.5]
      [表情:脸红][动作:Happy 0][情感:3]
    """

    explicit_voice_emotion: str | None = None
    explicit_emotion: str | None = None
    explicit_motion: str | None = None
    legacy_voice_emotion: str | None = None
    legacy_emotion: str | None = None
    emotion_strength: float | None = None

    for raw_label, raw_value in _TAG_RE.findall(raw_text):
        label = _normalize_label(raw_label)
        value = raw_value.strip()

        if label in _VOICE_EMOTION_KEYS:
            explicit_voice_emotion = explicit_voice_emotion or value
        elif label in _EMOTION_KEYS:
            explicit_emotion = explicit_emotion or value
        elif label in _MOTION_KEYS:
            explicit_motion = explicit_motion or value
        elif raw_label in _LEGACY_VOICE_KEYS:
            legacy_voice_emotion = legacy_voice_emotion or value
        elif raw_label in _LEGACY_EMOTION_KEYS:
            legacy_emotion = legacy_emotion or value
        elif label in _STRENGTH_KEYS:
            emotion_strength = _parse_emotion_strength(value)

    if explicit_voice_emotion is not None:
        voice_emotion = explicit_voice_emotion
        emotion = explicit_emotion or legacy_emotion
        motion = explicit_motion
    else:
        voice_emotion = explicit_emotion or legacy_voice_emotion
        emotion = explicit_motion or legacy_emotion
        motion = None

    clean = _ALL_TAGS_RE.sub("", raw_text).strip()

    return ParsedTags(
        voice_emotion=voice_emotion,
        emotion=emotion,
        motion=motion,
        emotion_strength=emotion_strength,
        clean_text=clean,
    )
