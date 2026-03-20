"""Tests for the TranslatorService and the aligned mio.tts.segment output format.

Covers:
  - TranslatorService unit tests (parse, single, batch, failure fallback)
  - TTS segment field completeness when translator is disabled (default)
  - TTS segment field completeness when translator is enabled (mocked)
  - Multiple user inputs producing stable output schema
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from mio_server.main import AppState, create_app
from mio_server.tag_mapper import TagMapper
from mio_server.tag_parser import parse_tags
from mio_server.translator import TranslatorService


class _MockModelClient:
    """Lightweight stand-in for AsyncTextModelClient (which uses __slots__)."""

    def __init__(self, return_value: str = "", *, side_effect: Exception | None = None):
        self.ainvoke = AsyncMock(return_value=return_value, side_effect=side_effect)

# ────────────────────────────────────────────────────────
# TTS segment 必需字段（不含 callback_url，那是可选的）
# ────────────────────────────────────────────────────────
REQUIRED_TTS_FIELDS = {
    "text", "text_zh", "text_ja", "language",
    "voice_emotion", "emotion", "motion", "emotion_strength", "sentiment_level",
    "timestamp", "batch_id", "seq", "total", "is_last",
    "session_id", "turn_id",
}
ALLOWED_EMOTION_STRENGTHS = {0.1, 0.3, 0.5, 0.7, 0.9}
MAPPING_PATH = Path(__file__).resolve().parents[1] / "mio_server" / "assets" / "mappings" / "tag_mapping.json"


# ═══════════════════════════════════════════════════════
#  Part 1 — TranslatorService 单元测试
# ═══════════════════════════════════════════════════════

class TestParseTranslation:
    """_parse_translation 纯函数测试"""

    def test_single_line_clean(self):
        assert TranslatorService._parse_translation("こんにちは", 1) == ["こんにちは"]

    def test_single_line_strips_numbering(self):
        assert TranslatorService._parse_translation("1. こんにちは", 1) == ["こんにちは"]

    def test_batch_exact_match(self):
        raw = "1. こんにちは\n2. さようなら\n3. ありがとう"
        result = TranslatorService._parse_translation(raw, 3)
        assert result == ["こんにちは", "さようなら", "ありがとう"]

    def test_batch_extra_lines_truncated(self):
        raw = "こんにちは\nさようなら\nありがとう\nすみません"
        result = TranslatorService._parse_translation(raw, 2)
        assert result == ["こんにちは", "さようなら"]

    def test_batch_fewer_lines_padded(self):
        raw = "こんにちは"
        result = TranslatorService._parse_translation(raw, 3)
        assert result == ["こんにちは", "", ""]

    def test_empty_input(self):
        assert TranslatorService._parse_translation("", 1) == [""]

    def test_blank_lines_skipped(self):
        raw = "\n  \nこんにちは\n\nさようなら\n"
        result = TranslatorService._parse_translation(raw, 2)
        assert result == ["こんにちは", "さようなら"]

    def test_bullet_prefix_stripped(self):
        raw = "- こんにちは\n* さようなら"
        result = TranslatorService._parse_translation(raw, 2)
        assert result == ["こんにちは", "さようなら"]


class TestTagParsing:
    def test_parse_new_english_tags(self):
        parsed = parse_tags("[voice_emotion:joy][emotion:smile][motion:nod][emotion_strength:0.5]\n你好呀")
        assert parsed.voice_emotion == "joy"
        assert parsed.emotion == "smile"
        assert parsed.motion == "nod"
        assert parsed.emotion_strength == 0.5
        assert parsed.clean_text == "你好呀"

    def test_parse_legacy_chinese_tags(self):
        parsed = parse_tags("[表情:脸红][动作:Happy 0][情感:3]\n哼，才不是。")
        assert parsed.voice_emotion == "脸红"
        assert parsed.emotion == "Happy 0"
        assert parsed.motion is None
        assert parsed.emotion_strength == 0.5
        assert parsed.clean_text == "哼，才不是。"

    def test_parse_legacy_english_tags(self):
        parsed = parse_tags("[emotion:joy][motion:smile][emotion_strength:0.5]\n你好呀")
        assert parsed.voice_emotion == "joy"
        assert parsed.emotion == "smile"
        assert parsed.motion is None
        assert parsed.emotion_strength == 0.5


class TestTagMapperSchema:
    def test_map_three_tag_schema(self):
        mapper = TagMapper(MAPPING_PATH)
        mapped = mapper.map(
            voice_emotion="curiosity",
            emotion="star_eyes",
            motion="nod",
            emotion_strength=0.5,
        )
        assert mapped.voice_emotion == "curiosity"
        assert mapped.emotion == "star_eyes"
        assert mapped.motion == "nod"
        assert mapped.sentiment_level == 3

    def test_map_freeform_body_motion_to_library(self):
        mapper = TagMapper(MAPPING_PATH)
        mapped = mapper.map(
            voice_emotion="serenity",
            emotion="serious",
            motion="点头确认",
            emotion_strength=0.3,
        )
        assert mapped.motion == "nod"


class TestTranslatorServiceDisabled:
    """translator_enabled=False 或 client=None 时的行为"""

    @pytest.mark.asyncio
    async def test_disabled_returns_original(self):
        svc = TranslatorService(model_client=None, enabled=False)
        texts, ok = await svc.translate_batch(["你好"], lang="ja")
        assert texts == ["你好"]
        assert ok is False

    @pytest.mark.asyncio
    async def test_none_client_returns_original(self):
        svc = TranslatorService(model_client=None, enabled=True)
        assert svc.available is False
        texts, ok = await svc.translate_batch(["你好世界"], lang="ja")
        assert texts == ["你好世界"]
        assert ok is False

    @pytest.mark.asyncio
    async def test_empty_list(self):
        svc = TranslatorService(model_client=None)
        texts, ok = await svc.translate_batch([], lang="ja")
        assert texts == []
        assert ok is True


class TestTranslatorServiceWithMock:
    """用 mock client 验证翻译调用和输出"""

    @pytest.mark.asyncio
    async def test_single_ja_translation(self):
        client = _MockModelClient("こんにちは")
        svc = TranslatorService(client, enabled=True)
        texts, ok = await svc.translate_batch(["你好"], lang="ja")
        assert ok is True
        assert texts == ["こんにちは"]
        client.ainvoke.assert_awaited_once()
        prompt: str = client.ainvoke.call_args[0][0]
        assert "中日翻译器" in prompt
        assert "你好" in prompt

    @pytest.mark.asyncio
    async def test_single_en_translation(self):
        client = _MockModelClient("Hello")
        svc = TranslatorService(client, enabled=True)
        texts, ok = await svc.translate_batch(["你好"], lang="en")
        assert ok is True
        assert texts == ["Hello"]
        prompt: str = client.ainvoke.call_args[0][0]
        assert "Chinese to English" in prompt

    @pytest.mark.asyncio
    async def test_batch_ja_translation(self):
        client = _MockModelClient("1. こんにちは\n2. さようなら")
        svc = TranslatorService(client, enabled=True)
        texts, ok = await svc.translate_batch(["你好", "再见"], lang="ja")
        assert ok is True
        assert texts == ["こんにちは", "さようなら"]
        prompt: str = client.ainvoke.call_args[0][0]
        assert "逐行翻译" in prompt

    @pytest.mark.asyncio
    async def test_model_exception_fallback(self):
        client = _MockModelClient("", side_effect=RuntimeError("connection refused"))
        svc = TranslatorService(client, enabled=True)
        texts, ok = await svc.translate_batch(["你好"], lang="ja")
        assert ok is False
        assert texts == ["你好"]


# ═══════════════════════════════════════════════════════
#  Part 2 — TTS segment 格式端到端测试
# ═══════════════════════════════════════════════════════

@pytest.fixture()
def client() -> Iterator[TestClient]:
    """默认 client（translator 关闭）"""
    app = create_app(database_path=":memory:", start_scheduler=False)
    with TestClient(app) as c:
        yield c


def _create_session(client: TestClient, user_id: str) -> str:
    resp = client.post(
        "/v1/mio/sessions",
        json={"user_id": user_id, "timezone": "Asia/Shanghai", "locale": "zh-CN", "capabilities": {"tts": True}},
    )
    assert resp.status_code == 200
    return resp.json()["session_id"]


def _send_and_wait(client: TestClient, session_id: str, user_id: str, text: str) -> str:
    resp = client.post(
        f"/v1/mio/sessions/{session_id}/messages",
        json={"user_id": user_id, "input": {"type": "text", "text": text}},
    )
    assert resp.status_code == 200
    turn_id = resp.json()["turn_id"]
    deadline = time.monotonic() + 5
    while True:
        turn = client.app.state.mio.repository.get_turn(turn_id)
        if turn and turn.get("completed_at"):
            return turn_id
        if time.monotonic() > deadline:
            raise AssertionError("turn did not complete in time")
        time.sleep(0.02)


def _get_tts_segments(client: TestClient, session_id: str) -> list[dict[str, Any]]:
    events = client.app.state.mio.event_bus.replay_since(session_id, 0)
    return [e.data for e in events if e.event == "mio.tts.segment"]


def _assert_tts_segment_schema(seg: dict[str, Any]) -> None:
    """验证单个 TTS segment 包含所有必需字段且类型正确"""
    missing = REQUIRED_TTS_FIELDS - set(seg.keys())
    assert not missing, f"TTS segment 缺少字段: {missing}"

    assert isinstance(seg["text"], str) and seg["text"]
    assert isinstance(seg["text_zh"], str) and seg["text_zh"]
    assert isinstance(seg["text_ja"], str) and seg["text_ja"]
    assert seg["language"] == "Japanese"
    assert isinstance(seg["voice_emotion"], str)
    assert isinstance(seg["emotion"], str)
    assert isinstance(seg["motion"], str)
    assert seg["voice_emotion"].replace("-", "_").replace("_", "").islower()
    assert seg["emotion"].replace("-", "_").replace("_", "").islower()
    assert seg["motion"].replace("_", "").islower()
    assert isinstance(seg["emotion_strength"], float)
    assert seg["emotion_strength"] in ALLOWED_EMOTION_STRENGTHS
    assert isinstance(seg["sentiment_level"], int)
    assert isinstance(seg["timestamp"], float)
    assert isinstance(seg["batch_id"], str) and len(seg["batch_id"]) > 0
    assert isinstance(seg["seq"], int) and seg["seq"] >= 0
    assert isinstance(seg["total"], int) and seg["total"] >= 1
    assert isinstance(seg["is_last"], bool)
    assert isinstance(seg["session_id"], str)
    assert isinstance(seg["turn_id"], str)


class TestTTSSegmentFormatDisabled:
    """translator 关闭时的 TTS segment 格式验证"""

    def test_simple_message_produces_complete_segment(self, client: TestClient):
        session_id = _create_session(client, "u_tts_01")
        _send_and_wait(client, session_id, "u_tts_01", "你好")
        segments = _get_tts_segments(client, session_id)
        assert len(segments) >= 1
        for seg in segments:
            _assert_tts_segment_schema(seg)

    def test_disabled_translator_keeps_japanese_channel(self, client: TestClient):
        """translator 关闭时仍固定走 Japanese 通道，内容回退为原文"""
        session_id = _create_session(client, "u_tts_02")
        _send_and_wait(client, session_id, "u_tts_02", "今天天气真好")
        segments = _get_tts_segments(client, session_id)
        for seg in segments:
            _assert_tts_segment_schema(seg)
            assert seg["language"] == "Japanese"
            assert seg["text"] == seg["text_zh"]
            assert seg["text_ja"] == seg["text_zh"]

    def test_multiple_messages_stable_schema(self, client: TestClient):
        """多条用户消息，每条都应产生格式一致的 TTS segment"""
        session_id = _create_session(client, "u_tts_03")
        inputs = [
            "你好呀",
            "我今天面试了",
            "好累，想休息",
            "帮我查一下最新的AI模型",
            "我喜欢看动漫",
        ]
        for text in inputs:
            _send_and_wait(client, session_id, "u_tts_03", text)

        segments = _get_tts_segments(client, session_id)
        assert len(segments) >= len(inputs)
        for seg in segments:
            _assert_tts_segment_schema(seg)

    def test_seq_total_is_last_consistency(self, client: TestClient):
        """验证 seq/total/is_last 字段的一致性"""
        session_id = _create_session(client, "u_tts_04")
        _send_and_wait(client, session_id, "u_tts_04", "给我讲个笑话")
        segments = _get_tts_segments(client, session_id)
        for seg in segments:
            assert seg["seq"] == 0
            assert seg["total"] == 1
            assert seg["is_last"] is True

    def test_batch_id_unique_per_segment(self, client: TestClient):
        """每条消息的 batch_id 应唯一"""
        session_id = _create_session(client, "u_tts_05")
        _send_and_wait(client, session_id, "u_tts_05", "第一条")
        _send_and_wait(client, session_id, "u_tts_05", "第二条")
        segments = _get_tts_segments(client, session_id)
        batch_ids = [seg["batch_id"] for seg in segments]
        assert len(batch_ids) == len(set(batch_ids)), "batch_id should be unique per segment"

    def test_timestamp_is_recent(self, client: TestClient):
        before = time.time()
        session_id = _create_session(client, "u_tts_06")
        _send_and_wait(client, session_id, "u_tts_06", "测试时间戳")
        after = time.time()
        segments = _get_tts_segments(client, session_id)
        for seg in segments:
            assert before <= seg["timestamp"] <= after + 1


class TestTTSSegmentFormatWithTranslator:
    """translator 开启（mock）时的 TTS segment 格式验证"""

    @pytest.fixture()
    def translated_client(self) -> Iterator[TestClient]:
        """构建一个 translator 开启 + mock 翻译客户端的 test app"""
        app = create_app(database_path=":memory:", start_scheduler=False)
        state: AppState = app.state.mio

        mock_client = _MockModelClient("テスト翻訳")
        state.translator = TranslatorService(mock_client, enabled=True)
        state.orchestrator.translator = state.translator
        state.orchestrator.translator_target_language = "Japanese"

        with TestClient(app) as c:
            yield c

    def test_translated_segment_has_japanese(self, translated_client: TestClient):
        session_id = _create_session(translated_client, "u_ja_01")
        _send_and_wait(translated_client, session_id, "u_ja_01", "你好")
        segments = _get_tts_segments(translated_client, session_id)
        assert len(segments) >= 1
        for seg in segments:
            _assert_tts_segment_schema(seg)
            assert seg["language"] == "Japanese"
            assert seg["text_ja"] == "テスト翻訳"
            assert seg["text"] == "テスト翻訳"
            assert seg["text_zh"] != "テスト翻訳"

    def test_translated_text_zh_preserved(self, translated_client: TestClient):
        """翻译后 text_zh 仍然是中文原文"""
        session_id = _create_session(translated_client, "u_ja_02")
        _send_and_wait(translated_client, session_id, "u_ja_02", "我很开心")
        segments = _get_tts_segments(translated_client, session_id)
        for seg in segments:
            assert seg["text_zh"]
            assert seg["text_zh"] != seg["text_ja"]

    def test_translation_failure_keeps_japanese_channel(self) -> None:
        """翻译失败时保持 Japanese 通道，但文本回退为原文"""
        app = create_app(database_path=":memory:", start_scheduler=False)
        state: AppState = app.state.mio

        failing_client = _MockModelClient("", side_effect=RuntimeError("model down"))
        state.translator = TranslatorService(failing_client, enabled=True)
        state.orchestrator.translator = state.translator
        state.orchestrator.translator_target_language = "Japanese"

        with TestClient(app) as c:
            session_id = _create_session(c, "u_ja_fail")
            _send_and_wait(c, session_id, "u_ja_fail", "翻译应该失败")
            segments = _get_tts_segments(c, session_id)
            for seg in segments:
                _assert_tts_segment_schema(seg)
                assert seg["language"] == "Japanese"
                assert seg["text"] == seg["text_zh"]
                assert seg["text_ja"] == seg["text_zh"]

    def test_multiple_inputs_all_translated(self, translated_client: TestClient):
        session_id = _create_session(translated_client, "u_ja_03")
        for text in ["你好", "再见", "谢谢", "对不起"]:
            _send_and_wait(translated_client, session_id, "u_ja_03", text)
        segments = _get_tts_segments(translated_client, session_id)
        assert len(segments) >= 4
        for seg in segments:
            _assert_tts_segment_schema(seg)
            assert seg["language"] == "Japanese"
