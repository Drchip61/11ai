from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Settings
from .prompt_loader import PromptLoader
from .vector_store import VectorHit, VectorStore


class MemoryRetriever:
    def __init__(
        self,
        *,
        settings: Settings,
        prompt_loader: PromptLoader,
        persona: str,
        stores: dict[str, VectorStore],
    ) -> None:
        self.settings = settings
        self.prompt_loader = prompt_loader
        self.persona = persona
        self.stores = stores
        persist_dir = None
        if settings.vector_store_backend.lower() == "chroma":
            persist_dir = Path(settings.chroma_persist_directory) / "static_memory"
        self.static_store = VectorStore(
            collection_name=f"static_memory_{persona}",
            settings=settings,
            persist_directory=persist_dir,
        )
        self._load_static_memories()

    def _load_static_memories(self) -> None:
        items = self.prompt_loader.get_static_memories(self.persona)
        self.static_store.clear()
        self.static_store.add_batch(
            doc_ids=[item.get("id", f"static_{index}") for index, item in enumerate(items)],
            contents=[item["content"] for item in items],
            metadatas=[
                {
                    "id": item.get("id", f"static_{index}"),
                    "category": item.get("category", "identity"),
                    "source": item.get("source", "static_memory"),
                }
                for index, item in enumerate(items)
            ],
        )

    def retrieve(self, *, user_id: str, query: str, session_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
        if self.settings.memory_retrieval_mode.lower() == "quota":
            return self._retrieve_quota(user_id=user_id, query=query, session_id=session_id)
        return self._retrieve_weighted(user_id=user_id, query=query, session_id=session_id)

    def _retrieve_quota(self, *, user_id: str, query: str, session_id: str | None) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        specs = [
            ("summary", self.settings.retrieval_quota_summary, {"user_id": user_id}),
            ("episodic", self.settings.retrieval_quota_episodic, {"user_id": user_id}),
            ("relationship", self.settings.retrieval_quota_relationship, {"user_id": user_id}),
            ("viewer", self.settings.retrieval_quota_viewer, {"user_id": user_id}),
            ("stance", self.settings.retrieval_quota_stance, {"user_id": user_id}),
        ]
        for kind, quota, where in specs:
            if quota <= 0:
                continue
            hits = self.stores[kind].search(query=query, top_k=quota, where=where)
            result[kind] = _hits_to_payload(hits)
        result["static"] = _hits_to_payload(self.static_store.search(query=query, top_k=max(1, self.settings.retrieval_quota_summary)))
        return result

    def _retrieve_weighted(self, *, user_id: str, query: str, session_id: str | None) -> dict[str, list[dict[str, Any]]]:
        weights = {
            "summary": 0.95,
            "episodic": 1.0,
            "relationship": 1.1,
            "viewer": 1.15,
            "stance": 1.2,
            "static": 0.9,
        }
        grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in weights}
        searches = {
            "summary": self.stores["summary"].search(query=query, top_k=self.settings.retrieval_limit, where={"user_id": user_id}),
            "episodic": self.stores["episodic"].search(query=query, top_k=self.settings.retrieval_limit, where={"user_id": user_id}),
            "relationship": self.stores["relationship"].search(query=query, top_k=self.settings.retrieval_limit, where={"user_id": user_id}),
            "viewer": self.stores["viewer"].search(query=query, top_k=self.settings.retrieval_limit, where={"user_id": user_id}),
            "stance": self.stores["stance"].search(query=query, top_k=self.settings.retrieval_limit, where={"user_id": user_id}),
            "static": self.static_store.search(query=query, top_k=self.settings.retrieval_limit),
        }
        for kind, hits in searches.items():
            adjusted = sorted(hits, key=lambda item: item.score / weights[kind])
            grouped[kind] = _hits_to_payload(adjusted[: min(3, self.settings.retrieval_limit)])
        return grouped

    def rebuild_static_assets(self) -> None:
        self._load_static_memories()


def _hits_to_payload(hits: list[VectorHit]) -> list[dict[str, Any]]:
    return [
        {
            "id": hit.id,
            "content": hit.content,
            "score": hit.score,
            "metadata": hit.metadata,
        }
        for hit in hits
        if hit.content
    ]
