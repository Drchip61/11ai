from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings

logger = logging.getLogger(__name__)

try:
    from langchain_chroma import Chroma
    from langchain_core.documents import Document
except Exception:  # pragma: no cover - optional dependency fallback
    Chroma = None
    Document = None

try:
    from langchain_huggingface import HuggingFaceEmbeddings
except Exception:  # pragma: no cover - optional dependency fallback
    HuggingFaceEmbeddings = None


@dataclass(slots=True)
class VectorHit:
    id: str
    content: str
    metadata: dict[str, Any]
    score: float


class HashingEmbeddings:
    """Deterministic local embeddings used when remote models are unavailable."""

    def __init__(self, dimensions: int = 256) -> None:
        self.dimensions = dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        values = [0.0] * self.dimensions
        for token in _tokenize(text):
            digest = hashlib.sha1(token.encode("utf-8")).hexdigest()
            index = int(digest[:8], 16) % self.dimensions
            values[index] += 1.0
        norm = math.sqrt(sum(value * value for value in values))
        if norm == 0:
            return values
        return [value / norm for value in values]


def build_embeddings(settings: Settings) -> Any:
    provider = settings.embedding_provider.lower()
    if provider == "huggingface" and HuggingFaceEmbeddings is not None:
        try:
            return HuggingFaceEmbeddings(model_name=settings.embedding_model)
        except Exception as error:  # pragma: no cover - network/model availability
            logger.warning("HuggingFace embedding unavailable, fallback to hashing: %s", error)
    return HashingEmbeddings()


class VectorStore:
    def __init__(
        self,
        *,
        collection_name: str,
        settings: Settings,
        persist_directory: Path | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.settings = settings
        self._lock = threading.RLock()
        self._embeddings = build_embeddings(settings)
        self._memory_docs: dict[str, tuple[str, dict[str, Any], list[float]]] = {}
        self._backend = "memory"
        self._store = None

        should_use_chroma = settings.vector_store_backend.lower() == "chroma" and Chroma is not None and Document is not None
        if should_use_chroma:
            os.environ.setdefault("ANONYMIZED_TELEMETRY", "FALSE")
            chroma_kwargs: dict[str, Any] = {
                "collection_name": collection_name,
                "embedding_function": self._embeddings,
            }
            if persist_directory is not None:
                persist_directory.mkdir(parents=True, exist_ok=True)
                chroma_kwargs["persist_directory"] = str(persist_directory)
            try:
                self._store = Chroma(**chroma_kwargs)
                self._backend = "chroma"
            except Exception as error:  # pragma: no cover - chroma init failure fallback
                logger.warning("Chroma init failed for %s, fallback to memory store: %s", collection_name, error)

    @property
    def backend(self) -> str:
        return self._backend

    def count(self) -> int:
        with self._lock:
            if self._backend == "chroma":
                return int(self._store._collection.count())
            return len(self._memory_docs)

    def add(self, *, doc_id: str, content: str, metadata: dict[str, Any]) -> None:
        self.add_batch(doc_ids=[doc_id], contents=[content], metadatas=[metadata])

    def add_batch(self, *, doc_ids: list[str], contents: list[str], metadatas: list[dict[str, Any]]) -> None:
        if not doc_ids:
            return
        with self._lock:
            cleaned_metadatas = [_sanitize_metadata(metadata) for metadata in metadatas]
            if self._backend == "chroma":
                documents = [Document(page_content=content, metadata=metadata) for content, metadata in zip(contents, cleaned_metadatas)]
                self._store.add_documents(documents=documents, ids=doc_ids)
                return

            vectors = self._embeddings.embed_documents(contents)
            for doc_id, content, metadata, vector in zip(doc_ids, contents, cleaned_metadatas, vectors):
                self._memory_docs[doc_id] = (content, metadata, vector)

    def upsert(self, *, doc_id: str, content: str, metadata: dict[str, Any]) -> None:
        with self._lock:
            if self._backend == "chroma":
                self._store.delete(ids=[doc_id])
                self.add(doc_id=doc_id, content=content, metadata=metadata)
                return
            vector = self._embeddings.embed_query(content)
            self._memory_docs[doc_id] = (content, metadata, vector)

    def delete(self, doc_ids: list[str]) -> None:
        if not doc_ids:
            return
        with self._lock:
            if self._backend == "chroma":
                self._store.delete(ids=doc_ids)
                return
            for doc_id in doc_ids:
                self._memory_docs.pop(doc_id, None)

    def clear(self) -> None:
        with self._lock:
            if self._backend == "chroma":
                existing = self._store._collection.get()
                ids = existing.get("ids") or []
                if ids:
                    self._store.delete(ids=ids)
                return
            self._memory_docs.clear()

    def get_all(self) -> list[VectorHit]:
        with self._lock:
            if self._backend == "chroma":
                payload = self._store._collection.get()
                ids = payload.get("ids") or []
                documents = payload.get("documents") or []
                metadatas = payload.get("metadatas") or []
                return [
                    VectorHit(id=doc_id, content=content, metadata=metadata or {}, score=0.0)
                    for doc_id, content, metadata in zip(ids, documents, metadatas)
                ]
            return [
                VectorHit(id=doc_id, content=content, metadata=metadata, score=0.0)
                for doc_id, (content, metadata, _vector) in self._memory_docs.items()
            ]

    def search(self, *, query: str, top_k: int = 5, where: dict[str, Any] | None = None) -> list[VectorHit]:
        with self._lock:
            if self._backend == "chroma":
                kwargs: dict[str, Any] = {"k": top_k}
                if where:
                    kwargs["filter"] = where
                try:
                    results = self._store.similarity_search_with_score(query=query, **kwargs)
                except Exception as error:  # pragma: no cover - chroma runtime failure
                    logger.warning("Chroma search failed for %s, fallback to memory search: %s", self.collection_name, error)
                    return self._search_memory(query=query, top_k=top_k, where=where)
                return [
                    VectorHit(
                        id=(doc.metadata or {}).get("id", ""),
                        content=doc.page_content,
                        metadata=doc.metadata or {},
                        score=float(score),
                    )
                    for doc, score in results
                ]

            return self._search_memory(query=query, top_k=top_k, where=where)

    def ensure_healthy(self) -> bool:
        with self._lock:
            if self._backend != "chroma":
                return True
            try:
                if int(self._store._collection.count()) == 0:
                    return True
                self._store.similarity_search_with_score(query="health_check", k=1)
                return True
            except Exception as error:  # pragma: no cover - recovery path
                logger.warning("Vector index unhealthy for %s: %s", self.collection_name, error)
                payload = self._store._collection.get()
                ids = payload.get("ids") or []
                documents = payload.get("documents") or []
                metadatas = payload.get("metadatas") or []
                if ids:
                    self._store.delete(ids=ids)
                    restored = [Document(page_content=content, metadata=metadata or {}) for content, metadata in zip(documents, metadatas)]
                    if restored:
                        self._store.add_documents(restored, ids=ids)
                return False

    def _search_memory(self, *, query: str, top_k: int, where: dict[str, Any] | None) -> list[VectorHit]:
        query_vector = self._embeddings.embed_query(query)
        hits: list[VectorHit] = []
        for doc_id, (content, metadata, vector) in self._memory_docs.items():
            if where and not _metadata_matches(metadata, where):
                continue
            similarity = _cosine_similarity(query_vector, vector)
            score = 1.0 - similarity
            hits.append(VectorHit(id=doc_id, content=content, metadata=metadata, score=score))
        hits.sort(key=lambda item: item.score)
        return hits[:top_k]


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    numerator = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return numerator / (left_norm * right_norm)


def _metadata_matches(metadata: dict[str, Any], where: dict[str, Any]) -> bool:
    if "$or" in where:
        clauses = where.get("$or", [])
        return any(_metadata_matches(metadata, clause) for clause in clauses)
    for key, expected in where.items():
        if metadata.get(key) != expected:
            return False
    return True


def _tokenize(text: str) -> list[str]:
    base = re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z0-9_]+", text.lower())
    tokens: list[str] = []
    for chunk in base:
        tokens.append(chunk)
        if re.fullmatch(r"[\u4e00-\u9fff]+", chunk):
            tokens.extend(chunk[index:index + 2] for index in range(max(0, len(chunk) - 1)))
    return [token for token in tokens if token]


def _sanitize_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            cleaned[key] = value
        else:
            cleaned[key] = str(value)
    return cleaned
