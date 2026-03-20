from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .ids import create_id, now_iso


@dataclass(slots=True)
class StreamEvent:
    id: int
    event: str
    data: dict[str, Any]
    created_at: str


class SessionEventBus:
    def __init__(self, backlog_limit: int = 200) -> None:
        self._backlog_limit = backlog_limit
        self._next_ids: dict[str, int] = defaultdict(lambda: 1)
        self._backlogs: dict[str, list[StreamEvent]] = defaultdict(list)
        self._queues: dict[str, dict[str, asyncio.Queue[StreamEvent]]] = defaultdict(dict)

    def publish(self, session_id: str, event: str, data: dict[str, Any]) -> StreamEvent:
        envelope = StreamEvent(
            id=self._next_ids[session_id],
            event=event,
            data=data,
            created_at=now_iso(),
        )
        self._next_ids[session_id] += 1

        backlog = self._backlogs[session_id]
        backlog.append(envelope)
        if len(backlog) > self._backlog_limit:
            backlog.pop(0)

        for queue in self._queues[session_id].values():
            queue.put_nowait(envelope)

        return envelope

    def replay_since(self, session_id: str, cursor: int = 0) -> list[StreamEvent]:
        return [event for event in self._backlogs.get(session_id, []) if event.id > cursor]

    def subscribe(self, session_id: str) -> tuple[str, asyncio.Queue[StreamEvent]]:
        key = create_id("sub")
        queue: asyncio.Queue[StreamEvent] = asyncio.Queue()
        self._queues[session_id][key] = queue
        return key, queue

    def unsubscribe(self, session_id: str, key: str) -> None:
        self._queues.get(session_id, {}).pop(key, None)
