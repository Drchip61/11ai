from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .config import Settings
from .prompt_loader import PromptLoader
from .vector_store import VectorStore

logger = logging.getLogger(__name__)


class StyleBank:
    def __init__(self, *, settings: Settings, prompt_loader: PromptLoader, persona: str) -> None:
        self.settings = settings
        self.prompt_loader = prompt_loader
        self.persona = persona
        self.meta = prompt_loader.get_style_bank_meta(persona)
        persist_dir = None
        if settings.vector_store_backend.lower() == "chroma":
            persist_dir = Path(settings.chroma_persist_directory) / "style_bank"
        self.store = VectorStore(
            collection_name=f"style_bank_{persona}",
            settings=settings,
            persist_directory=persist_dir,
        )
        self._load()

    def _load(self) -> None:
        corpus_path = self.prompt_loader.get_style_bank_corpus_path(self.persona)
        if corpus_path is None or not corpus_path.exists():
            return
        rows: list[dict[str, Any]] = []
        for line in corpus_path.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            rows.append(json.loads(raw))
        self.store.clear()
        self.store.add_batch(
            doc_ids=[row["id"] for row in rows],
            contents=[row["text"] for row in rows],
            metadatas=[
                {
                    "id": row["id"],
                    "category": row.get("category", "general"),
                    "situation": row.get("situation", "any"),
                }
                for row in rows
            ],
        )

    def retrieve(self, *, query: str, situation: str | None = None, top_k: int | None = None) -> list[str]:
        if not query.strip():
            return []
        where = None
        if situation:
            where = {"$or": [{"situation": situation}, {"situation": "any"}]}
        hits = self.store.search(
            query=query,
            top_k=top_k or self.meta.get("retrieval_count", self.settings.style_bank_top_k),
            where=where,
        )
        examples: list[str] = []
        for hit in hits:
            category = hit.metadata.get("category")
            label = self.meta.get("categories", {}).get(category, category)
            if label:
                examples.append(f"[{label}] {hit.content}")
            else:
                examples.append(hit.content)
        return examples

    def debug_state(self) -> dict[str, Any]:
        return {
            "backend": self.store.backend,
            "count": self.store.count(),
            "persona": self.persona,
        }
