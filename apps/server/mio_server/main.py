from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .config import get_settings, is_memory_database_path, resolve_database_path, resolve_runtime_path
from .database import create_database
from .event_bus import SessionEventBus, StreamEvent
from .ids import create_id, now_iso
from .memory_runtime import MemoryRuntime
from .model_provider import ModelProvider
from .prompt_loader import PromptLoader
from .repository import MioRepository
from .services import DialogueOrchestrator, ProactiveScheduler
from .style_bank import StyleBank
from .tag_mapper import TagMapper
from .translator import TranslatorService


class CreateSessionRequest(BaseModel):
    user_id: str
    channel: str = "app"
    locale: str = "zh-CN"
    timezone: str = "Asia/Shanghai"
    capabilities: dict[str, bool] = Field(default_factory=dict)
    metadata: dict[str, Any] | None = None


class MessageInput(BaseModel):
    type: str = "text"
    text: str


class SendMessageRequest(BaseModel):
    user_id: str
    message_id: str | None = None
    input: MessageInput
    client_context: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


class InterruptRequest(BaseModel):
    user_id: str
    turn_id: str | None = None
    reason: str = "user_barge_in"


class CorrectionBody(BaseModel):
    field: str
    old_value: Any | None = None
    new_value: Any


class CorrectionSource(BaseModel):
    session_id: str | None = None
    turn_id: str | None = None


class MemoryCorrectRequest(BaseModel):
    user_id: str
    memory_id: str
    correction: CorrectionBody
    source: CorrectionSource


class BridgeStartRequest(BaseModel):
    user_id: str
    text: str
    session_id: str | None = None
    timestamp: float | None = None
    channel: str = "bridge"
    locale: str = "zh-CN"
    timezone: str = "Asia/Shanghai"
    capabilities: dict[str, bool] = Field(default_factory=lambda: {"tts": True})
    metadata: dict[str, Any] | None = None


class BridgeReplyRequest(BridgeStartRequest):
    timeout_s: float = 30.0
    poll_interval_s: float = 0.05


class BridgeInterruptRequest(BaseModel):
    session_id: str
    turn_id: str | None = None
    reason: str = "bridge_interrupt"


class AppState:
    def __init__(self, database_path: Path | str | None = None, start_scheduler: bool = True) -> None:
        settings = get_settings()
        chosen_database = str(database_path or settings.database_path)
        if is_memory_database_path(chosen_database):
            settings = replace(settings, database_path=":memory:", vector_store_backend="memory")
            resolved = Path(":memory:")
        else:
            resolved = resolve_database_path(chosen_database)
        self.settings = settings
        self.connection = create_database(resolved)
        self.repository = MioRepository(self.connection)
        self.event_bus = SessionEventBus()
        self.prompt_loader = PromptLoader(
            prompts_dir=resolve_runtime_path(settings.prompts_directory),
            personas_dir=resolve_runtime_path(settings.personas_directory),
        )
        self.model_provider = ModelProvider(settings)
        self.memory_runtime = MemoryRuntime(
            settings=settings,
            prompt_loader=self.prompt_loader,
            persona=settings.default_persona,
        )
        self.style_bank = StyleBank(
            settings=settings,
            prompt_loader=self.prompt_loader,
            persona=settings.default_persona,
        )
        mapping_path = resolve_runtime_path(settings.prompts_directory).parent / "mappings" / "tag_mapping.json"
        self.tag_mapper = TagMapper(mapping_path)
        translator_client = self.model_provider.create_translator_client()
        self.translator = TranslatorService(
            translator_client,
            enabled=settings.translator_enabled,
        )
        self.orchestrator = DialogueOrchestrator(
            self.repository,
            self.event_bus,
            settings=settings,
            prompt_loader=self.prompt_loader,
            memory_runtime=self.memory_runtime,
            style_bank=self.style_bank,
            tag_mapper=self.tag_mapper,
            speaker_client=self.model_provider.create_speaker_client(),
            small_model_client=self.model_provider.create_small_model_client(),
            translator=self.translator,
        )
        self.scheduler = ProactiveScheduler(self.repository, self.event_bus)
        self.start_scheduler = start_scheduler

    async def startup(self) -> None:
        self.memory_runtime.ensure_healthy()
        self.memory_runtime.rebuild(self.repository)
        if self.start_scheduler:
            self.scheduler.start()

    async def shutdown(self) -> None:
        await self.scheduler.stop()
        self.repository.close()


def _get_or_create_bridge_session(
    state: AppState,
    *,
    user_id: str,
    session_id: str | None,
    channel: str,
    locale: str,
    timezone: str,
    capabilities: dict[str, bool],
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    if session_id:
        session = state.repository.get_session(session_id)
        if session:
            if session["user_id"] != user_id:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "code": "SESSION_USER_MISMATCH",
                        "message": "session does not belong to the specified user",
                    },
                )
            return session

    session = state.repository.get_latest_session_for_user(user_id)
    if session:
        return session

    return state.repository.create_session(
        user_id=user_id,
        channel=channel,
        timezone=timezone,
        language=locale,
        display_name=(metadata or {}).get("display_name"),
        capabilities=capabilities,
    )


def _collect_turn_events(
    state: AppState,
    *,
    session_id: str,
    turn_id: str,
) -> list[StreamEvent]:
    return [
        event
        for event in state.event_bus.replay_since(session_id, 0)
        if event.data.get("turn_id") == turn_id
    ]


def _get_turn_bridge_status(
    state: AppState,
    *,
    session_id: str,
    turn_id: str,
) -> dict[str, Any]:
    turn = state.repository.get_turn(turn_id)
    if not turn or turn["session_id"] != session_id:
        raise HTTPException(
            status_code=404,
            detail={"code": "TURN_NOT_FOUND", "message": "turn not found"},
        )

    events = _collect_turn_events(state, session_id=session_id, turn_id=turn_id)
    segment = next(
        (event.data for event in reversed(events) if event.event == "mio.tts.segment"),
        None,
    )
    error = next(
        (event.data for event in reversed(events) if event.event == "response.error"),
        None,
    )

    return {
        "session_id": session_id,
        "turn_id": turn_id,
        "status": turn["status"],
        "completed": bool(turn.get("completed_at")),
        "segment": segment,
        "error": error,
    }


def _start_bridge_turn(state: AppState, request_body: BridgeStartRequest) -> dict[str, Any]:
    session = _get_or_create_bridge_session(
        state,
        user_id=request_body.user_id,
        session_id=request_body.session_id,
        channel=request_body.channel,
        locale=request_body.locale,
        timezone=request_body.timezone,
        capabilities=request_body.capabilities,
        metadata=request_body.metadata,
    )
    accepted = state.orchestrator.submit_message(
        session_id=session["session_id"],
        user_id=request_body.user_id,
        input_text=request_body.text,
    )
    return {
        "accepted": True,
        "session_id": session["session_id"],
        "turn_id": accepted["turn_id"],
        "trace_id": accepted["trace_id"],
    }


async def _wait_for_bridge_segment(
    state: AppState,
    *,
    session_id: str,
    turn_id: str,
    timeout_s: float,
    poll_interval_s: float,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        status = _get_turn_bridge_status(state, session_id=session_id, turn_id=turn_id)
        if status["segment"] is not None:
            return status["segment"]
        if status["error"] is not None:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": status["error"].get("code", "DOWNSTREAM_UNAVAILABLE"),
                    "message": status["error"].get("message", "turn failed"),
                },
            )
        if status["status"] in {"failed", "interrupted"}:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "TURN_NOT_COMPLETED",
                    "message": f"turn ended with status {status['status']}",
                },
            )
        if asyncio.get_running_loop().time() >= deadline:
            state.orchestrator.interrupt(
                session_id=session_id,
                turn_id=turn_id,
                reason="bridge_timeout",
            )
            raise HTTPException(
                status_code=504,
                detail={
                    "code": "BRIDGE_TIMEOUT",
                    "message": "timed out waiting for bridge reply",
                },
            )
        await asyncio.sleep(poll_interval_s)


def _sse_encode(event: str, data: dict[str, Any], event_id: int | None = None) -> bytes:
    payload = []
    if event_id is not None:
        payload.append(f"id: {event_id}")
    payload.append(f"event: {event}")
    payload.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    payload.append("")
    return "\n".join(payload).encode("utf-8")


def create_app(*, database_path: Path | str | None = None, start_scheduler: bool = True) -> FastAPI:
    state = AppState(database_path=database_path, start_scheduler=start_scheduler)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await state.startup()
        try:
            yield
        finally:
            await state.shutdown()

    app = FastAPI(title="Mio Server", lifespan=lifespan)
    app.state.mio = state

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "mio-server"}

    @app.post("/v1/mio/sessions")
    async def create_session(request_body: CreateSessionRequest) -> dict[str, Any]:
        session = state.repository.create_session(
            user_id=request_body.user_id,
            channel=request_body.channel,
            timezone=request_body.timezone,
            language=request_body.locale,
            display_name=(request_body.metadata or {}).get("display_name"),
            capabilities=request_body.capabilities,
        )
        stage = state.repository.get_context_state(request_body.user_id, session["session_id"])["relationship_state"]["stage"]
        return {
            "session_id": session["session_id"],
            "event_stream_url": f"/v1/mio/sessions/{session['session_id']}/events",
            "conversation_state": "bootstrap",
            "relationship_stage": stage,
            "trace_id": create_id("tr"),
        }

    @app.get("/v1/mio/sessions/{session_id}/events")
    async def stream_events(session_id: str, request: Request, cursor: int = 0) -> StreamingResponse:
        session = state.repository.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail={"code": "SESSION_NOT_FOUND", "message": "session not found"})

        header_cursor = request.headers.get("X-Session-Resume-From")
        resume_cursor = cursor if cursor > 0 else int(header_cursor or "0")

        async def event_generator() -> AsyncIterator[bytes]:
            yield _sse_encode("session.ready", {"session_id": session_id, "cursor": resume_cursor})

            for replayed in state.event_bus.replay_since(session_id, resume_cursor):
                yield _sse_encode(replayed.event, replayed.data, replayed.id)

            subscriber_id, queue = state.event_bus.subscribe(session_id)
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                        yield _sse_encode(event.event, event.data, event.id)
                    except TimeoutError:
                        yield _sse_encode("keepalive", {"ts": now_iso()})
            finally:
                state.event_bus.unsubscribe(session_id, subscriber_id)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.post("/v1/mio/sessions/{session_id}/messages")
    async def send_message(session_id: str, request_body: SendMessageRequest) -> dict[str, Any]:
        if not state.repository.get_session(session_id):
            raise HTTPException(status_code=404, detail={"code": "SESSION_NOT_FOUND", "message": "session not found"})

        accepted = state.orchestrator.submit_message(
            session_id=session_id,
            user_id=request_body.user_id,
            input_text=request_body.input.text,
        )
        return {
            "accepted": True,
            "session_id": session_id,
            "turn_id": accepted["turn_id"],
            "trace_id": accepted["trace_id"],
            "stream_mode": "sse",
        }

    @app.post("/v1/mio/bridge/start")
    async def bridge_start(request_body: BridgeStartRequest) -> dict[str, Any]:
        return _start_bridge_turn(state, request_body)

    @app.get("/v1/mio/bridge/sessions/{session_id}/turns/{turn_id}")
    async def bridge_turn_status(session_id: str, turn_id: str) -> dict[str, Any]:
        return _get_turn_bridge_status(state, session_id=session_id, turn_id=turn_id)

    @app.post("/v1/mio/bridge/reply")
    async def bridge_reply(request_body: BridgeReplyRequest) -> dict[str, Any]:
        started = _start_bridge_turn(state, request_body)
        segment = await _wait_for_bridge_segment(
            state,
            session_id=started["session_id"],
            turn_id=started["turn_id"],
            timeout_s=request_body.timeout_s,
            poll_interval_s=request_body.poll_interval_s,
        )
        result = dict(segment)
        if request_body.timestamp is not None:
            result["timestamp"] = request_body.timestamp
        return result

    @app.post("/v1/mio/bridge/interrupt")
    async def bridge_interrupt(request_body: BridgeInterruptRequest) -> dict[str, Any]:
        if not state.repository.get_session(request_body.session_id):
            raise HTTPException(
                status_code=404,
                detail={"code": "SESSION_NOT_FOUND", "message": "session not found"},
            )
        active_turn = state.repository.get_active_turn(request_body.session_id)
        turn_id = request_body.turn_id or (active_turn or {}).get("turn_id")
        if not turn_id:
            return {
                "accepted": True,
                "session_id": request_body.session_id,
                "turn_id": None,
                "interrupt_state": "ignored_already_completed",
            }
        result = state.orchestrator.interrupt(
            request_body.session_id,
            turn_id,
            request_body.reason,
        )
        return {
            "accepted": result["accepted"],
            "session_id": request_body.session_id,
            "turn_id": turn_id,
            "interrupt_state": "ignored_already_completed" if result["ignored"] else "requested",
        }

    @app.post("/v1/mio/sessions/{session_id}/interrupt")
    async def interrupt(session_id: str, request_body: InterruptRequest) -> dict[str, Any]:
        if not state.repository.get_session(session_id):
            raise HTTPException(status_code=404, detail={"code": "SESSION_NOT_FOUND", "message": "session not found"})

        active_turn = state.repository.get_active_turn(session_id)
        turn_id = request_body.turn_id or (active_turn or {}).get("turn_id")
        if not turn_id:
            return {
                "accepted": True,
                "session_id": session_id,
                "turn_id": None,
                "interrupt_state": "ignored_already_completed",
            }

        result = state.orchestrator.interrupt(session_id, turn_id, request_body.reason)
        return {
          "accepted": result["accepted"],
          "session_id": session_id,
          "turn_id": turn_id,
          "interrupt_state": "ignored_already_completed" if result["ignored"] else "requested",
        }

    @app.post("/v1/mio/memory/correct")
    async def correct_memory(request_body: MemoryCorrectRequest) -> dict[str, Any]:
        replacement = state.repository.correct_memory(
            user_id=request_body.user_id,
            memory_id=request_body.memory_id,
            title=f"{request_body.correction.field} 更正",
            payload={
                "field": request_body.correction.field,
                "old_value": request_body.correction.old_value,
                "new_value": request_body.correction.new_value,
            },
            trace_id=create_id("tr"),
            source_turn_id=request_body.source.turn_id or create_id("t"),
        )
        if not replacement:
            raise HTTPException(status_code=404, detail={"code": "MEMORY_NOT_FOUND", "message": "memory not found"})
        state.memory_runtime.rebuild(state.repository)

        return {
            "accepted": True,
            "memory_id": request_body.memory_id,
            "replacement_memory_id": replacement["memory_id"],
            "status": "superseded",
        }

    @app.delete("/v1/mio/users/{user_id}/memory/{memory_id}")
    async def delete_memory(user_id: str, memory_id: str) -> dict[str, Any]:
        deleted = state.repository.delete_memory(user_id=user_id, memory_id=memory_id, trace_id=create_id("tr"))
        if not deleted:
            raise HTTPException(status_code=404, detail={"code": "MEMORY_NOT_FOUND", "message": "memory not found"})
        state.memory_runtime.rebuild(state.repository)

        return {"accepted": True, "memory_id": memory_id, "status": "deleted"}

    @app.get("/v1/mio/users/{user_id}/memory")
    async def list_memories(user_id: str, category: str | None = None, status: str = "active", limit: int = 20) -> dict[str, Any]:
        items = state.repository.list_all_memories(user_id, category=category, status=status, limit=limit)
        return {
            "items": [
                {
                    "memory_id": item["memory_id"],
                    "category": item["kind"],
                    "viewer_category": item.get("category"),
                    "topic": item.get("topic"),
                    "polarity": item.get("polarity"),
                    "title": item["title"],
                    "payload": item["payload"],
                    "status": item["status"],
                    "confidence": item["confidence"],
                    "source_turn_id": item["source_turn_id"],
                    "last_seen_at": item["last_seen_at"],
                }
                for item in items
            ]
        }

    @app.post("/v1/mio/memory/reindex")
    async def rebuild_memory_index() -> dict[str, Any]:
        state.memory_runtime.rebuild(state.repository)
        return {
            "accepted": True,
            "status": "rebuilt",
            "collections": sorted(state.memory_runtime.stores.keys()),
        }

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=detail)

    return app


app = create_app()
