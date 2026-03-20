from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Settings
from .memory_retriever import MemoryRetriever
from .prompt_loader import PromptLoader
from .repository import MioRepository
from .vector_store import VectorStore


class MemoryRuntime:
    def __init__(self, *, settings: Settings, prompt_loader: PromptLoader, persona: str) -> None:
        self.settings = settings
        self.prompt_loader = prompt_loader
        self.persona = persona
        self.stores = {
            "summary": self._make_store("summary"),
            "episodic": self._make_store("episodic"),
            "relationship": self._make_store("relationship"),
            "viewer": self._make_store("viewer"),
            "stance": self._make_store("stance"),
        }
        self.retriever = MemoryRetriever(
            settings=settings,
            prompt_loader=prompt_loader,
            persona=persona,
            stores=self.stores,
        )

    def _make_store(self, name: str) -> VectorStore:
        persist_dir = None
        if self.settings.vector_store_backend.lower() == "chroma":
            persist_dir = Path(self.settings.chroma_persist_directory) / name
        return VectorStore(
            collection_name=f"mio_{name}_{self.persona}",
            settings=self.settings,
            persist_directory=persist_dir,
        )

    def rebuild(self, repository: MioRepository) -> None:
        for store in self.stores.values():
            store.clear()

        for summary in repository.list_session_summaries_for_index():
            self.index_summary(summary)
        for memory in repository.list_memories_for_index():
            self.index_memory(memory)
        self.retriever.rebuild_static_assets()

    def ensure_healthy(self) -> None:
        for store in self.stores.values():
            store.ensure_healthy()
        self.retriever.static_store.ensure_healthy()

    def index_summary(self, summary: dict[str, Any]) -> None:
        self.stores["summary"].upsert(
            doc_id=summary["summary_id"],
            content=summary["summary_text"],
            metadata={
                "id": summary["summary_id"],
                "user_id": summary["user_id"],
                "session_id": summary["session_id"],
                "kind": "summary",
            },
        )

    def index_memory(self, memory: dict[str, Any]) -> None:
        kind = memory["kind"]
        if kind not in self.stores:
            return
        self.stores[kind].upsert(
            doc_id=memory["memory_id"],
            content=_memory_content(memory),
            metadata={
                "id": memory["memory_id"],
                "user_id": memory["user_id"],
                "kind": kind,
                "category": memory.get("category"),
                "topic": memory.get("topic"),
                "polarity": memory.get("polarity"),
                "source_turn_id": memory.get("source_turn_id"),
            },
        )

    def remove_memory(self, memory: dict[str, Any]) -> None:
        kind = memory["kind"]
        if kind in self.stores:
            self.stores[kind].delete([memory["memory_id"]])

    def retrieve(self, *, user_id: str, query: str, session_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
        return self.retriever.retrieve(user_id=user_id, query=query, session_id=session_id)


def _memory_content(memory: dict[str, Any]) -> str:
    payload = memory.get("payload", {})
    parts = [memory.get("title", "")]
    for key in ["summary", "statement", "original_text", "detected_topic", "detail"]:
        value = payload.get(key)
        if isinstance(value, str):
            parts.append(value)
    topic = memory.get("topic")
    if topic:
        parts.append(topic)
    return " ".join(part.strip() for part in parts if part and str(part).strip())
