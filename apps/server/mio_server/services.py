from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings
from .event_bus import SessionEventBus
from .ids import create_id, now_iso
from .memory_formatter import format_context_for_prompt, format_search_result
from .memory_runtime import MemoryRuntime
from .model_provider import AsyncTextModelClient
from .prompt_loader import PromptLoader
from .repository import MioRepository
from .style_bank import StyleBank
from .tag_mapper import MappedTags, TagMapper
from .tag_parser import ParsedTags, parse_tags
from .translator import TranslatorService

logger = logging.getLogger(__name__)

SEARCH_HINT_RE = re.compile(r"(最新|今天|现在|最近|查一下|帮我查|搜一下|新闻|价格|版本|政策|比赛)")
CORRECTION_RE = re.compile(r"(记错|不是|你搞错|更正一下)")
DELETE_RE = re.compile(r"(别记|不要记|删掉|删除这条记忆)")
LOW_MOOD_RE = re.compile(r"(累|难受|焦虑|烦|崩溃|失眠|低落|压力大|想哭)")
HAPPY_RE = re.compile(r"(开心|高兴|兴奋|太棒|顺利|通过了)")
ADVICE_RE = re.compile(r"(怎么办|怎么做|要不要|给我个建议|帮我想想)")
PREFERENCE_RE = re.compile(r"我(?:很|挺|比较|特别)?(?P<polarity>喜欢|爱|讨厌|不喜欢|受不了|回避|害怕)(?P<topic>[^，。！？]{1,20})")
STANCE_RE = re.compile(r"(我觉得|我认为|在我看来|我支持|我反对|我更喜欢|我更偏向)")

EVENT_HINTS = [
    {"keyword": re.compile(r"面试"), "title": "面试", "due_hours": 24},
    {"keyword": re.compile(r"考试"), "title": "考试", "due_hours": 24},
    {"keyword": re.compile(r"旅行|出差"), "title": "出行", "due_hours": 48},
    {"keyword": re.compile(r"复诊|看医生"), "title": "复诊", "due_hours": 48},
    {"keyword": re.compile(r"谈判|汇报|会议"), "title": "重要安排", "due_hours": 24},
]


class ThinkerService:
    def analyze(self, input_text: str) -> dict[str, Any]:
        need_search = bool(SEARCH_HINT_RE.search(input_text))
        intent = self._detect_intent(input_text)
        return {
            "intent": intent,
            "user_emotion": self._detect_emotion(input_text),
            "need_search": need_search,
            "need_memory_read": True,
            "followup_style": "search" if need_search else self._detect_followup_style(intent, input_text),
            "safety_flags": [],
            "no_write": bool(re.search(r"(别记这种话|不要记这种话|no-write)", input_text, flags=re.I)),
        }

    def _detect_intent(self, input_text: str) -> str:
        if DELETE_RE.search(input_text):
            return "memory_delete"
        if CORRECTION_RE.search(input_text) and re.search(r"(我不是|不是.*人|不是.*学校|不是.*城市)", input_text):
            return "memory_correction"
        if LOW_MOOD_RE.search(input_text):
            return "share_feeling"
        if ADVICE_RE.search(input_text):
            return "ask_advice"
        if SEARCH_HINT_RE.search(input_text):
            return "ask_fact"
        if re.search(r"(今天|刚刚|刚才|我去|我做了|我通过了|我面试完了|我最近|我平时)", input_text):
            return "share_update"
        return "casual_chat"

    def _detect_emotion(self, input_text: str) -> dict[str, Any]:
        if LOW_MOOD_RE.search(input_text):
            level = 4 if "崩溃" in input_text or "想哭" in input_text else 3
            return {"primary": "sad_hurt", "level": level}
        if HAPPY_RE.search(input_text):
            return {"primary": "happy_excited", "level": 3}
        if SEARCH_HINT_RE.search(input_text):
            return {"primary": "curious", "level": 2}
        return {"primary": "neutral", "level": 1}

    def _detect_followup_style(self, intent: str, input_text: str) -> str:
        if intent == "share_feeling":
            return "comfort"
        if intent == "ask_advice":
            return "plan"
        if intent in {"memory_correction", "memory_delete"}:
            return "repair"
        if "?" in input_text or "？" in input_text:
            return "ask"
        return "ask"


class SearchService:
    async def search(self, query: str) -> dict[str, Any]:
        await asyncio.sleep(1.3)
        return {
            "facts": [
                f"你问的是“{query}”。",
                "当前版本已经接入了结构化搜索链路，但默认仍是本地 Stub 结果。",
                "后续只要配置外部搜索服务，这里就能替换成真实联网搜索。",
            ],
            "sources": [{"title": "Mio Local Search Stub", "url": "https://example.invalid/mio-search-stub"}],
            "confidence": 0.42,
            "freshness": "simulated",
        }


class EmotionMapperService:
    """Maps LLM-parsed tags (or rule-based fallbacks) to the predefined
    voice_emotion / emotion / motion / emotion_strength assets via TagMapper."""

    _FALLBACK_VOICE_EMOTION: dict[str, str] = {
        "share_feeling": "worry",
        "memory_correction": "acceptance",
        "memory_delete": "acceptance",
        "ask_fact": "curiosity",
        "ask_advice": "contemplation",
    }
    _FALLBACK_EMOTION: dict[str, str] = {
        "share_feeling": "troubled",
        "memory_correction": "serious",
        "memory_delete": "serious",
        "ask_fact": "star_eyes",
        "ask_advice": "serious",
    }
    _FALLBACK_MOTION: dict[str, str] = {
        "share_feeling": "lower_head",
        "memory_correction": "nod",
        "memory_delete": "shake_head",
        "ask_fact": "look_up_think",
        "ask_advice": "hand_on_chin",
    }
    _FALLBACK_STRENGTH: dict[str, float] = {
        "share_feeling": 0.5,
        "memory_correction": 0.3,
        "memory_delete": 0.3,
        "ask_fact": 0.3,
        "ask_advice": 0.5,
    }

    def __init__(self, tag_mapper: TagMapper) -> None:
        self.tag_mapper = tag_mapper

    def map_from_tags(self, parsed: ParsedTags) -> MappedTags:
        """Resolve LLM-produced tags through TagMapper."""
        return self.tag_mapper.map(
            voice_emotion=parsed.voice_emotion,
            emotion=parsed.emotion,
            motion=parsed.motion,
            emotion_strength=parsed.emotion_strength,
        )

    def map_fallback(self, analysis: dict[str, Any], reply_text: str) -> MappedTags:
        """Rule-based fallback when no LLM tags are available."""
        intent = analysis["intent"]
        voice_emotion = self._FALLBACK_VOICE_EMOTION.get(intent) or self._voice_emotion_from_analysis(analysis)
        emotion = self._FALLBACK_EMOTION.get(intent) or self._emotion_from_analysis(analysis)
        motion = self._FALLBACK_MOTION.get(intent)
        emotion_strength = self._FALLBACK_STRENGTH.get(
            intent,
            self._strength_from_level(analysis["user_emotion"]["level"]),
        )
        if "哼" in reply_text:
            voice_emotion = "irritation"
            emotion = "hmph"
            motion = motion or "hands_on_hips"
            emotion_strength = max(emotion_strength, 0.3)
        if motion is None:
            motion = self._motion_from_analysis(analysis)
        return self.tag_mapper.map(
            voice_emotion=voice_emotion,
            emotion=emotion,
            motion=motion,
            emotion_strength=emotion_strength,
        )

    @staticmethod
    def _voice_emotion_from_analysis(analysis: dict[str, Any]) -> str:
        primary = analysis["user_emotion"]["primary"]
        return {
            "sad_hurt": "sadness",
            "happy_excited": "joy",
            "curious": "curiosity",
            "neutral": "serenity",
        }.get(primary, "serenity")

    @staticmethod
    def _motion_from_analysis(analysis: dict[str, Any]) -> str:
        primary = analysis["user_emotion"]["primary"]
        return {
            "sad_hurt": "lower_head",
            "happy_excited": "bounce_happy",
            "curious": "look_up_think",
            "neutral": "idle_still",
        }.get(primary, "idle_still")

    @staticmethod
    def _emotion_from_analysis(analysis: dict[str, Any]) -> str:
        primary = analysis["user_emotion"]["primary"]
        return {
            "sad_hurt": "troubled",
            "happy_excited": "smile",
            "curious": "star_eyes",
            "neutral": "serious",
        }.get(primary, "serious")

    @staticmethod
    def _strength_from_level(level: int) -> float:
        return {
            1: 0.3,
            2: 0.3,
            3: 0.5,
            4: 0.7,
            5: 0.9,
        }.get(level, 0.3)


class ContextAssembler:
    def __init__(self, repository: MioRepository, memory_runtime: MemoryRuntime, style_bank: StyleBank) -> None:
        self.repository = repository
        self.memory_runtime = memory_runtime
        self.style_bank = style_bank

    def assemble(self, *, user_id: str, session_id: str, user_text: str, analysis: dict[str, Any]) -> dict[str, Any]:
        state = self.repository.get_context_state(user_id, session_id)
        retrieved_memories: dict[str, list[dict[str, Any]]] = {}
        if analysis["need_memory_read"] and user_text.strip():
            retrieved_memories = self.memory_runtime.retrieve(user_id=user_id, query=user_text, session_id=session_id)
            self.repository.touch_memory_recalls(retrieved_memories)
        style_examples = self.style_bank.retrieve(query=user_text, situation=analysis["followup_style"])
        return {
            **state,
            "retrieved_memories": retrieved_memories,
            "style_examples": style_examples,
        }


class SpeakerService:
    def __init__(
        self,
        *,
        settings: Settings,
        prompt_loader: PromptLoader,
        llm_client: AsyncTextModelClient | None,
        tag_mapper: TagMapper,
    ) -> None:
        self.settings = settings
        self.prompt_loader = prompt_loader
        self.llm_client = llm_client
        self.emotion_mapper = EmotionMapperService(tag_mapper)
        self.character_profile = prompt_loader.get_character_profile(settings.default_persona)

    def build_ack(self, analysis: dict[str, Any]) -> dict[str, Any]:
        text = "哼，我先帮你看一下。" if analysis["need_search"] else "我在。"
        mapped = self.emotion_mapper.map_fallback(analysis, text)
        return _build_reply_payload(text, mapped)

    async def build_reply(
        self,
        *,
        analysis: dict[str, Any],
        context: dict[str, Any],
        user_text: str,
        search_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_text, from_llm = await self._compose_text(
            analysis=analysis, context=context, user_text=user_text, search_result=search_result,
        )
        if from_llm:
            parsed = parse_tags(raw_text)
            mapped = self.emotion_mapper.map_from_tags(parsed)
            return _build_reply_payload(parsed.clean_text, mapped)
        mapped = self.emotion_mapper.map_fallback(analysis, raw_text)
        return _build_reply_payload(raw_text, mapped)

    async def _compose_text(
        self,
        *,
        analysis: dict[str, Any],
        context: dict[str, Any],
        user_text: str,
        search_result: dict[str, Any] | None,
    ) -> tuple[str, bool]:
        """Return (text, from_llm).  *from_llm* is True when the text
        came from the LLM and may contain inline tags."""
        if self.llm_client is None:
            return self._compose_fallback_text(
                analysis=analysis, context=context, user_text=user_text, search_result=search_result,
            ), False

        prompt = self.prompt_loader.load_template(
            "speaker/reply.txt",
            system_prompt=self.prompt_loader.get_system_prompt(self.settings.default_persona),
            character_profile=self.character_profile.to_prompt(),
            context_block=format_context_for_prompt(context),
            search_block=format_search_result(search_result),
            user_text=user_text,
        )
        try:
            generated = await self.llm_client.ainvoke(prompt)
            cleaned = _clean_model_text(generated)
            if cleaned:
                return cleaned, True
        except Exception as error:  # pragma: no cover - live model failure fallback
            logger.warning("Speaker LLM failed, fallback to heuristic reply: %s", error)
        return self._compose_fallback_text(
            analysis=analysis, context=context, user_text=user_text, search_result=search_result,
        ), False

    def _compose_fallback_text(
        self,
        *,
        analysis: dict[str, Any],
        context: dict[str, Any],
        user_text: str,
        search_result: dict[str, Any] | None,
    ) -> str:
        stage = context["relationship_state"]["stage"]
        prefix = "哼，" if stage == "initial_contact" else ("笨蛋，" if stage == "close" else "")

        if analysis["intent"] == "memory_correction":
            return f"{prefix}我知道了，我会按你刚刚说的更新，不再沿用旧的记法。"
        if analysis["intent"] == "memory_delete":
            return f"{prefix}这条我就不留了，也不会再拿它出来烦你。"
        if analysis["need_search"] and search_result:
            facts = " ".join(f"{idx + 1}. {fact}" for idx, fact in enumerate(search_result["facts"][:3]))
            return f"{prefix}好了，我先给你整理重点。{facts}"
        if analysis["intent"] == "share_feeling":
            return f"{prefix}看得出来你今天被折腾得不轻。先别硬撑，缓一口气，再告诉我最卡你的那一段。"
        if analysis["intent"] == "ask_advice":
            return f"{prefix}别急着把自己逼死。你先把最想解决的那一小块扔给我，我们把它拆开。"
        if analysis["intent"] == "share_update" and re.search(r"(面试|考试|旅行|复诊|谈判)", user_text):
            return f"{prefix}这件事我记下了。等到你该出结果的时候，我会回来问你一句。"

        profile_memories = context.get("viewer_profile_memories", [])
        retrieved = context.get("retrieved_memories", {})
        if profile_memories:
            return f"{prefix}我有在跟着你的节奏。像你之前提过的“{profile_memories[0]['title']}”，这次你想从哪里继续。"
        for key in ["viewer", "episodic", "relationship"]:
            items = retrieved.get(key) or []
            if items:
                return f"{prefix}我还记得一点你刚刚这类事的脉络。你继续说，我帮你往下接。"

        return f"{prefix}我在听。你继续说，我不会把你丢在这儿。"


def _build_reply_payload(text: str, mapped: MappedTags) -> dict[str, Any]:
    return {
        "text": text,
        "voice_emotion": mapped.voice_emotion,
        "emotion": mapped.emotion,
        "motion": mapped.motion,
        "emotion_strength": mapped.emotion_strength,
        "sentiment_level": mapped.sentiment_level,
        "expression": mapped.expression,
        "sentiment": mapped.sentiment,
    }


class ReflectorService:
    def __init__(
        self,
        *,
        prompt_loader: PromptLoader,
        small_model_client: AsyncTextModelClient | None,
    ) -> None:
        self.prompt_loader = prompt_loader
        self.small_model_client = small_model_client

    async def reflect(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        user_text: str,
        reply_text: str,
        analysis: dict[str, Any],
        context: dict[str, Any],
        recent_turns: list[dict[str, Any]],
    ) -> dict[str, Any]:
        summary_text = await self._build_summary(user_text=user_text, reply_text=reply_text, recent_turns=recent_turns)
        return {
            "summary": summary_text,
            "memory_candidates": [] if analysis["no_write"] else await self._build_memory_candidates(user_id, turn_id, user_text, analysis),
            "relationship_delta": self._build_relationship_delta(analysis, context),
            "proactive_plan": self._build_proactive_plan(user_id, session_id, turn_id, user_text, analysis, context),
        }

    async def _build_summary(self, *, user_text: str, reply_text: str, recent_turns: list[dict[str, Any]]) -> str:
        if self.small_model_client is not None:
            try:
                if len(recent_turns) >= 3:
                    prompt = self.prompt_loader.load_template(
                        "memory/periodic_summary.txt",
                        recent_interactions="\n".join(
                            f"- 用户：{item['input_text']} / Mio：{item.get('visible_reply_text') or ''}"
                            for item in recent_turns[:4]
                        ),
                    )
                else:
                    prompt = self.prompt_loader.load_template(
                        "memory/interaction_summary.txt",
                        user_text=user_text,
                        reply_text=reply_text,
                    )
                generated = await self.small_model_client.ainvoke(prompt)
                cleaned = _clean_model_text(generated)
                if cleaned:
                    return cleaned
            except Exception as error:  # pragma: no cover - live model failure fallback
                logger.warning("Small-model summary failed, fallback to heuristic summary: %s", error)
        return f"用户说：{user_text}；Mio 回应：{reply_text}"

    async def _build_memory_candidates(self, user_id: str, turn_id: str, user_text: str, analysis: dict[str, Any]) -> list[dict[str, Any]]:
        now = now_iso()
        candidates: list[dict[str, Any]] = []

        for hint in EVENT_HINTS:
            if hint["keyword"].search(user_text):
                candidates.append(
                    {
                        "memory_id": create_id("mem"),
                        "user_id": user_id,
                        "kind": "episodic",
                        "title": f"{hint['title']}更新",
                        "payload": {"original_text": user_text, "detected_topic": hint["title"], "summary": user_text},
                        "confidence": 0.82,
                        "sensitivity": "normal",
                        "status": "active",
                        "source_turn_id": turn_id,
                        "first_seen_at": now,
                        "last_seen_at": now,
                        "last_recalled_at": None,
                    }
                )

        if analysis["intent"] == "share_feeling":
            candidates.append(
                {
                    "memory_id": create_id("mem"),
                    "user_id": user_id,
                    "kind": "relationship",
                    "title": "一次情绪承接",
                    "payload": {
                        "emotion": analysis["user_emotion"]["primary"],
                        "level": analysis["user_emotion"]["level"],
                        "summary": "用户在低落时被接住了一次。",
                    },
                    "confidence": 0.73,
                    "sensitivity": "normal",
                    "status": "active",
                    "source_turn_id": turn_id,
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "last_recalled_at": None,
                }
            )

        viewer_candidate = await self._extract_viewer_memory(user_id=user_id, turn_id=turn_id, user_text=user_text, now=now)
        if viewer_candidate:
            candidates.append(viewer_candidate)

        preference_candidate = await self._extract_preference(user_id=user_id, turn_id=turn_id, user_text=user_text, now=now)
        if preference_candidate:
            candidates.append(preference_candidate)

        stance_candidate = await self._extract_stance(user_id=user_id, turn_id=turn_id, user_text=user_text, now=now)
        if stance_candidate:
            candidates.append(stance_candidate)

        return candidates

    async def _extract_viewer_memory(self, *, user_id: str, turn_id: str, user_text: str, now: str) -> dict[str, Any] | None:
        category = _infer_viewer_category(user_text)
        if category is None:
            return None
        summary = user_text
        if self.small_model_client is not None:
            try:
                prompt = self.prompt_loader.load_template("memory/viewer_extract.txt", user_text=user_text)
                generated = await self.small_model_client.ainvoke(prompt)
                cleaned = _clean_model_text(generated)
                if cleaned:
                    summary = cleaned
            except Exception:  # pragma: no cover - live model failure fallback
                pass
        return {
            "memory_id": create_id("mem"),
            "user_id": user_id,
            "kind": "viewer",
            "category": category,
            "title": _viewer_title(category, summary),
            "payload": {"category": category, "summary": summary, "original_text": user_text},
            "confidence": 0.78,
            "sensitivity": "normal",
            "status": "active",
            "source_turn_id": turn_id,
            "first_seen_at": now,
            "last_seen_at": now,
            "last_recalled_at": None,
        }

    async def _extract_preference(self, *, user_id: str, turn_id: str, user_text: str, now: str) -> dict[str, Any] | None:
        match = PREFERENCE_RE.search(user_text)
        if not match:
            return None
        raw_polarity = match.group("polarity")
        topic = match.group("topic").strip(" 的了啊呀呢嘛")
        polarity = "like" if raw_polarity in {"喜欢", "爱"} else ("avoid" if raw_polarity in {"回避", "害怕"} else "dislike")
        summary = f"用户对{topic}表现出{raw_polarity}。"
        if self.small_model_client is not None:
            try:
                prompt = self.prompt_loader.load_template("memory/preference_extract.txt", user_text=user_text)
                generated = await self.small_model_client.ainvoke(prompt)
                cleaned = _clean_model_text(generated)
                if cleaned:
                    summary = cleaned
            except Exception:  # pragma: no cover - live model failure fallback
                pass
        return {
            "memory_id": create_id("mem"),
            "user_id": user_id,
            "kind": "preference",
            "topic": topic,
            "polarity": polarity,
            "title": f"{raw_polarity}{topic}",
            "payload": {"topic": topic, "polarity": polarity, "summary": summary, "original_text": user_text},
            "confidence": 0.81,
            "status": "active",
            "source_turn_id": turn_id,
            "first_seen_at": now,
            "last_seen_at": now,
            "last_recalled_at": None,
        }

    async def _extract_stance(self, *, user_id: str, turn_id: str, user_text: str, now: str) -> dict[str, Any] | None:
        if not STANCE_RE.search(user_text):
            return None
        statement = user_text.strip()
        topic = _topic_from_sentence(user_text)
        if self.small_model_client is not None:
            try:
                prompt = self.prompt_loader.load_template("memory/stance_extract.txt", user_text=user_text)
                generated = await self.small_model_client.ainvoke(prompt)
                cleaned = _clean_model_text(generated)
                if cleaned:
                    statement = cleaned
            except Exception:  # pragma: no cover - live model failure fallback
                pass
        return {
            "memory_id": create_id("mem"),
            "user_id": user_id,
            "kind": "stance",
            "topic": topic,
            "title": f"关于{topic}的看法",
            "payload": {"topic": topic, "statement": statement, "original_text": user_text},
            "confidence": 0.76,
            "status": "active",
            "superseded_by": None,
            "source_turn_id": turn_id,
            "first_seen_at": now,
            "last_seen_at": now,
            "last_recalled_at": None,
        }

    def _build_relationship_delta(self, analysis: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if analysis["intent"] == "share_feeling":
            return {"affinity": 2, "trust": 3, "warmth": 2, "friction": 0}
        if analysis["intent"] in {"memory_correction", "memory_delete"}:
            return {"affinity": 0, "trust": 1, "warmth": 1, "friction": -1, "stage": "repairing"}
        if context["relationship_state"]["affinity"] >= 25:
            return {"affinity": 1, "trust": 1, "warmth": 1, "friction": 0, "stage": "close"}
        return {"affinity": 1, "trust": 1, "warmth": 1, "friction": 0}

    def _build_proactive_plan(
        self,
        user_id: str,
        session_id: str,
        turn_id: str,
        user_text: str,
        analysis: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        for hint in EVENT_HINTS:
            if hint["keyword"].search(user_text):
                due_at = datetime.now(timezone.utc) + timedelta(hours=hint["due_hours"])
                return {
                    "plan_id": create_id("plan"),
                    "user_id": user_id,
                    "session_id": session_id,
                    "source_turn_id": turn_id,
                    "type": "checkin",
                    "reason": f"{hint['title']} follow-up",
                    "due_at": due_at.isoformat(),
                    "score_snapshot": {
                        "relevance": 0.9,
                        "emotional_need": analysis["user_emotion"]["level"] / 5,
                        "promise_weight": 0.85,
                        "relationship_bonus": context["relationship_state"]["affinity"] / 100,
                    },
                    "status": "pending",
                    "created_at": now_iso(),
                }

        if analysis["intent"] == "share_feeling":
            return {
                "plan_id": create_id("plan"),
                "user_id": user_id,
                "session_id": session_id,
                "source_turn_id": turn_id,
                "type": "followup",
                "reason": "emotion checkin",
                "due_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
                "score_snapshot": {
                    "relevance": 0.8,
                    "emotional_need": analysis["user_emotion"]["level"] / 5,
                    "promise_weight": 0.2,
                    "relationship_bonus": context["relationship_state"]["affinity"] / 100,
                },
                "status": "pending",
                "created_at": now_iso(),
            }
        return None


class ProactiveScheduler:
    def __init__(self, repository: MioRepository, event_bus: SessionEventBus, poll_seconds: int = 5) -> None:
        self.repository = repository
        self.event_bus = event_bus
        self.poll_seconds = poll_seconds
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            due_plans = self.repository.list_due_proactive_plans(now_iso())
            for plan in due_plans:
                self._deliver(plan)
            await asyncio.sleep(self.poll_seconds)

    def _deliver(self, plan: dict[str, Any]) -> None:
        session = self.repository.get_latest_session_for_user(plan["user_id"])
        if not session:
            return

        turn_id = create_id("t")
        if plan["type"] == "checkin":
            text = "哼，我只是顺手回来问一句。你之前那件事，后来结果怎么样了？"
        elif plan["type"] == "followup":
            text = "我不是在催你，只是想确认一下，你今天有没有比昨天好一点。"
        elif plan["type"] == "repair":
            text = "我回来补一句，前面那次如果让你不舒服了，我这次收着点说。"
        else:
            text = "我有件小事想跟你说，不过你现在忙的话就先算了。"

        self.event_bus.publish(
            session["session_id"],
            "response.created",
            {"session_id": session["session_id"], "turn_id": turn_id, "trace_id": create_id("tr"), "proactive": True},
        )
        self.event_bus.publish(
            session["session_id"],
            "mio.emotion",
            {
                "session_id": session["session_id"],
                "turn_id": turn_id,
                "voice_emotion": "love",
                "emotion": "smile",
                "emotion_strength": 0.3,
                "expression": "smile",
                "sentiment": 2,
            },
        )
        self.event_bus.publish(
            session["session_id"],
            "response.output_text.delta",
            {"session_id": session["session_id"], "turn_id": turn_id, "delta": text},
        )
        self.event_bus.publish(
            session["session_id"],
            "response.completed",
            {"session_id": session["session_id"], "turn_id": turn_id, "finish_reason": "proactive_delivered"},
        )
        self.repository.update_proactive_plan_status(plan["plan_id"], "delivered")


class DialogueOrchestrator:
    def __init__(
        self,
        repository: MioRepository,
        event_bus: SessionEventBus,
        *,
        settings: Settings,
        prompt_loader: PromptLoader,
        memory_runtime: MemoryRuntime,
        style_bank: StyleBank,
        tag_mapper: TagMapper,
        speaker_client: AsyncTextModelClient | None,
        small_model_client: AsyncTextModelClient | None,
        translator: TranslatorService | None = None,
    ) -> None:
        self.repository = repository
        self.event_bus = event_bus
        self.thinker = ThinkerService()
        self.context_assembler = ContextAssembler(repository, memory_runtime, style_bank)
        self.speaker = SpeakerService(settings=settings, prompt_loader=prompt_loader, llm_client=speaker_client, tag_mapper=tag_mapper)
        self.search_service = SearchService()
        self.reflector = ReflectorService(prompt_loader=prompt_loader, small_model_client=small_model_client)
        self.memory_runtime = memory_runtime
        self.translator = translator
        self.translator_target_language = settings.translator_target_language
        self.tasks: dict[str, asyncio.Task[None]] = {}

    def submit_message(self, *, session_id: str, user_id: str, input_text: str) -> dict[str, str]:
        active_turn = self.repository.get_active_turn(session_id)
        if active_turn:
            self.interrupt(session_id, active_turn["turn_id"], "superseded_by_new_input")

        trace_id = create_id("tr")
        analysis = self.thinker.analyze(input_text)
        turn = self.repository.create_turn(
            session_id=session_id,
            user_id=user_id,
            trace_id=trace_id,
            input_text=input_text,
            no_write=analysis["no_write"],
        )
        task = asyncio.create_task(
            self._process_turn(
                session_id=session_id,
                turn_id=turn["turn_id"],
                trace_id=trace_id,
                user_id=user_id,
                input_text=input_text,
                analysis=analysis,
            )
        )
        self.tasks[turn["turn_id"]] = task
        return {"turn_id": turn["turn_id"], "trace_id": trace_id}

    def interrupt(self, session_id: str, turn_id: str, reason: str) -> dict[str, Any]:
        task = self.tasks.get(turn_id)
        if task is None:
            return {"accepted": True, "ignored": True}
        task.cancel()
        self.repository.mark_turn_interrupted(turn_id)
        self.event_bus.publish(session_id, "response.interrupted", {"session_id": session_id, "turn_id": turn_id, "reason": reason})
        return {"accepted": True, "ignored": False}

    async def _process_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
        trace_id: str,
        user_id: str,
        input_text: str,
        analysis: dict[str, Any],
    ) -> None:
        visible_reply_text = ""
        try:
            self.repository.set_turn_analysis(turn_id, analysis)
            self.event_bus.publish(
                session_id,
                "response.created",
                {"session_id": session_id, "turn_id": turn_id, "trace_id": trace_id, "request_id": create_id("req")},
            )

            context = self.context_assembler.assemble(user_id=user_id, session_id=session_id, user_text=input_text, analysis=analysis)
            if analysis["need_search"]:
                ack = self.speaker.build_ack(analysis)
                await self._emit_reply(session_id, turn_id, ack)
                self.event_bus.publish(session_id, "tool.status", {"session_id": session_id, "turn_id": turn_id, "tool": "search", "status": "running"})
                search_task = asyncio.create_task(self.search_service.search(input_text))
                await asyncio.sleep(1.2)
                self.event_bus.publish(
                    session_id,
                    "tool.status",
                    {
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "tool": "search",
                        "status": "progress",
                        "progress_text": "我在帮你筛重点，先别急。",
                    },
                )
                search_result = await search_task
                self.event_bus.publish(
                    session_id,
                    "tool.status",
                    {"session_id": session_id, "turn_id": turn_id, "tool": "search", "status": "completed"},
                )
                reply = await self.speaker.build_reply(analysis=analysis, context=context, user_text=input_text, search_result=search_result)
            else:
                reply = await self.speaker.build_reply(analysis=analysis, context=context, user_text=input_text)

            visible_reply_text = reply["text"]
            await self._emit_reply(session_id, turn_id, reply)

            reflection = await self.reflector.reflect(
                user_id=user_id,
                session_id=session_id,
                turn_id=turn_id,
                user_text=input_text,
                reply_text=visible_reply_text,
                analysis=analysis,
                context=context,
                recent_turns=self.repository.list_recent_turn_pairs(user_id, limit=4),
            )
            summary_record = self.repository.add_session_summary(
                session_id=session_id,
                user_id=user_id,
                summary_text=reflection["summary"],
                start_turn_id=turn_id,
                end_turn_id=turn_id,
                salience_score=0.75,
            )
            self.memory_runtime.index_summary(summary_record)
            if not analysis["no_write"]:
                for memory in reflection["memory_candidates"]:
                    inserted = self.repository.insert_memory(memory)
                    self.memory_runtime.index_memory(inserted)
            if reflection["proactive_plan"]:
                self.repository.create_proactive_plan(reflection["proactive_plan"])
            self.repository.apply_relationship_delta(user_id, reflection["relationship_delta"])
            self.repository.complete_turn(turn_id=turn_id, visible_reply_text=visible_reply_text, interrupted=False)
            self.event_bus.publish(session_id, "response.completed", {"session_id": session_id, "turn_id": turn_id, "finish_reason": "completed"})
        except asyncio.CancelledError:
            self.repository.complete_turn(turn_id=turn_id, visible_reply_text=visible_reply_text, interrupted=True, status="interrupted")
            self.event_bus.publish(session_id, "response.completed", {"session_id": session_id, "turn_id": turn_id, "finish_reason": "interrupted"})
            raise
        except Exception as error:
            logger.exception("Dialogue turn failed")
            self.repository.complete_turn(turn_id=turn_id, visible_reply_text=visible_reply_text, interrupted=False, status="failed")
            self.event_bus.publish(
                session_id,
                "response.error",
                {"session_id": session_id, "turn_id": turn_id, "code": "INTERNAL_ERROR", "message": str(error), "retryable": True},
            )
            self.event_bus.publish(session_id, "response.completed", {"session_id": session_id, "turn_id": turn_id, "finish_reason": "error"})
        finally:
            self.tasks.pop(turn_id, None)

    async def _emit_reply(self, session_id: str, turn_id: str, reply: dict[str, Any]) -> None:
        self.event_bus.publish(
            session_id,
            "mio.emotion",
            {
                "session_id": session_id,
                "turn_id": turn_id,
                "voice_emotion": reply["voice_emotion"],
                "emotion": reply["emotion"],
                "emotion_strength": reply["emotion_strength"],
                "expression": reply["expression"],
                "sentiment": reply["sentiment"],
            },
        )
        self.event_bus.publish(
            session_id,
            "mio.action",
            {
                "session_id": session_id,
                "turn_id": turn_id,
                "motion": reply["motion"],
            },
        )

        text_zh = reply["text"]
        text_ja = text_zh
        language = "Japanese"

        can_translate = self.translator is not None and self.translator.available
        if can_translate:
            translated, ok = await self.translator.translate_batch([text_zh], lang="ja")
            if ok and translated[0]:
                text_ja = translated[0]

        # Downstream TTS always consumes the Japanese channel.
        tts_text = text_ja
        batch_id = str(uuid.uuid4())

        self.event_bus.publish(
            session_id,
            "mio.tts.segment",
            {
                "session_id": session_id,
                "turn_id": turn_id,
                "text": tts_text,
                "text_zh": text_zh,
                "text_ja": text_ja,
                "language": language,
                "voice_emotion": reply["voice_emotion"],
                "emotion": reply["emotion"],
                "emotion_strength": reply["emotion_strength"],
                "motion": reply["motion"],
                "sentiment_level": reply["sentiment_level"],
                "timestamp": time.time(),
                "batch_id": batch_id,
                "seq": 0,
                "total": 1,
                "is_last": True,
            },
        )
        for chunk in self._chunk_text(reply["text"]):
            self.event_bus.publish(
                session_id,
                "response.output_text.delta",
                {"session_id": session_id, "turn_id": turn_id, "delta": chunk},
            )
            await asyncio.sleep(0.02)

        self.event_bus.publish(session_id, "response.output_text.done", {"session_id": session_id, "turn_id": turn_id})

    @staticmethod
    def _chunk_text(text: str) -> list[str]:
        parts = [part.strip() for part in re.split(r"(?<=[，。！？])", text) if part.strip()]
        return parts or [text]


def _clean_model_text(text: str) -> str:
    cleaned = text.strip().strip("`")
    cleaned = re.sub(r"^\s*(回答|输出)[:：]\s*", "", cleaned)
    lines = [line.strip("- ").strip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return ""
    return " ".join(lines)


def _infer_viewer_category(user_text: str) -> str | None:
    if re.search(r"(我是|我在.+工作|我在.+上学|我是.+学生|我是.+老师|我是.+程序员|我读.+专业)", user_text):
        return "formal_profile"
    if re.search(r"(每天|经常|总是|通常|习惯|熬夜|早睡|晚睡|起床|作息)", user_text):
        return "habit"
    if re.search(r"(喜欢看|喜欢玩|追番|看剧|动漫|游戏|电影|小说|音乐|演唱会|火锅|咖啡)", user_text):
        return "entertainment"
    if re.search(r"(我家|室友|对象|朋友|同事|家里|宠物|猫|狗)", user_text):
        return "social"
    if re.search(r"(周末|平时|最近都|这阵子)", user_text):
        return "routine"
    return None


def _viewer_title(category: str, summary: str) -> str:
    labels = {
        "formal_profile": "用户的正式信息",
        "habit": "用户的习惯",
        "entertainment": "用户的娱乐偏好",
        "social": "用户的社交/家庭线索",
        "routine": "用户的近期日常节奏",
    }
    label = labels.get(category, "用户画像")
    shortened = summary[:24].strip()
    return f"{label}：{shortened}" if shortened else label


def _topic_from_sentence(text: str) -> str:
    compact = re.sub(r"(我觉得|我认为|在我看来|我支持|我反对|我更喜欢|我更偏向)", "", text)
    compact = re.split(r"[，。！？]", compact)[0].strip()
    compact = compact[:12].strip()
    return compact or "这个话题"
