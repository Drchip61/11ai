from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from .ids import create_id, now_iso


MEMORY_TABLES = {
    "episodic": "episodic_memory",
    "relationship": "relationship_memory",
    "viewer": "viewer_memory",
    "preference": "user_preference",
    "stance": "user_stance",
}

VIEWER_CATEGORY_ALIASES = {"profile": "viewer"}
VIEWER_SUBCATEGORIES = {"formal_profile", "habit", "entertainment", "routine", "social"}


def _parse_json(value: str | None, default: Any) -> Any:
    if value is None:
        return default
    return json.loads(value)


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


class MioRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.lock = threading.RLock()

    def close(self) -> None:
        with self.lock:
            self.connection.close()

    def create_session(
        self,
        *,
        user_id: str,
        channel: str,
        timezone: str,
        language: str,
        display_name: str | None,
        capabilities: dict[str, bool],
    ) -> dict[str, Any]:
        now = now_iso()
        session_id = create_id("s")

        with self.lock:
            self.connection.execute(
                """
                INSERT INTO user_profile (
                  user_id, display_name, timezone, language, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                  display_name = COALESCE(excluded.display_name, user_profile.display_name),
                  timezone = excluded.timezone,
                  language = excluded.language,
                  updated_at = excluded.updated_at
                """,
                (user_id, display_name, timezone, language, now, now),
            )
            self.ensure_relationship_state(user_id)
            self.ensure_mio_self_state(user_id)
            self.connection.execute(
                """
                INSERT INTO conversation_session (
                  session_id, user_id, channel, status, capabilities_json, started_at, last_active_at
                ) VALUES (?, ?, ?, 'active', ?, ?, ?)
                """,
                (session_id, user_id, channel, json.dumps(capabilities), now, now),
            )
            self.connection.commit()

        return self.get_session_or_throw(session_id)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM conversation_session WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return self._map_session(row) if row else None

    def get_latest_session_for_user(self, user_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM conversation_session WHERE user_id = ? ORDER BY last_active_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        return self._map_session(row) if row else None

    def get_session_or_throw(self, session_id: str) -> dict[str, Any]:
        session = self.get_session(session_id)
        if not session:
            raise KeyError(f"Session {session_id} not found")
        return session

    def touch_session(self, session_id: str) -> None:
        with self.lock:
            self.connection.execute(
                "UPDATE conversation_session SET last_active_at = ?, status = 'active' WHERE session_id = ?",
                (now_iso(), session_id),
            )
            self.connection.commit()

    def create_turn(self, *, session_id: str, user_id: str, trace_id: str, input_text: str, no_write: bool) -> dict[str, Any]:
        turn_id = create_id("t")
        with self.lock:
            self.connection.execute(
                """
                INSERT INTO conversation_turn (
                  turn_id, session_id, user_id, trace_id, input_text, visible_reply_text, intent,
                  user_emotion_json, need_search, interrupted, no_write, status, created_at
                ) VALUES (?, ?, ?, ?, ?, NULL, 'casual_chat', ?, 0, 0, ?, 'running', ?)
                """,
                (turn_id, session_id, user_id, trace_id, input_text, json.dumps({"primary": "neutral", "level": 1}), 1 if no_write else 0, now_iso()),
            )
            self.connection.commit()
        self.touch_session(session_id)
        return {"turn_id": turn_id}

    def set_turn_analysis(self, turn_id: str, analysis: dict[str, Any]) -> None:
        with self.lock:
            self.connection.execute(
                """
                UPDATE conversation_turn
                SET intent = ?, user_emotion_json = ?, need_search = ?, no_write = ?
                WHERE turn_id = ?
                """,
                (
                    analysis["intent"],
                    json.dumps(analysis["user_emotion"]),
                    1 if analysis["need_search"] else 0,
                    1 if analysis["no_write"] else 0,
                    turn_id,
                ),
            )
            self.connection.commit()

    def complete_turn(self, *, turn_id: str, visible_reply_text: str, interrupted: bool, status: str = "completed") -> None:
        with self.lock:
            self.connection.execute(
                """
                UPDATE conversation_turn
                SET visible_reply_text = ?, interrupted = ?, status = ?, completed_at = ?
                WHERE turn_id = ?
                """,
                (visible_reply_text, 1 if interrupted else 0, status, now_iso(), turn_id),
            )
            self.connection.commit()

    def mark_turn_interrupted(self, turn_id: str) -> None:
        with self.lock:
            self.connection.execute(
                "UPDATE conversation_turn SET interrupted = 1, status = 'interrupted' WHERE turn_id = ?",
                (turn_id,),
            )
            self.connection.commit()

    def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM conversation_turn WHERE turn_id = ?",
                (turn_id,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def get_active_turn(self, session_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.connection.execute(
                """
                SELECT turn_id
                FROM conversation_turn
                WHERE session_id = ? AND status = 'running'
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def add_session_summary(
        self,
        *,
        session_id: str,
        user_id: str,
        summary_text: str,
        start_turn_id: str,
        end_turn_id: str,
        salience_score: float,
    ) -> dict[str, Any]:
        summary_id = create_id("sum")
        created_at = now_iso()
        with self.lock:
            self.connection.execute(
                """
                INSERT INTO session_summary (
                  summary_id, session_id, user_id, summary_text, window_start_turn_id, window_end_turn_id, salience_score, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (summary_id, session_id, user_id, summary_text, start_turn_id, end_turn_id, salience_score, created_at),
            )
            self.connection.commit()
        return {
            "summary_id": summary_id,
            "session_id": session_id,
            "user_id": user_id,
            "summary_text": summary_text,
            "window_start_turn_id": start_turn_id,
            "window_end_turn_id": end_turn_id,
            "salience_score": salience_score,
            "created_at": created_at,
        }

    def list_session_summaries_for_index(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.connection.execute(
                """
                SELECT *
                FROM session_summary
                ORDER BY created_at DESC
                """
            ).fetchall()
        return [
            {
                "summary_id": row["summary_id"],
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "summary_text": row["summary_text"],
                "window_start_turn_id": row["window_start_turn_id"],
                "window_end_turn_id": row["window_end_turn_id"],
                "salience_score": row["salience_score"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_context_state(self, user_id: str, session_id: str) -> dict[str, Any]:
        return {
            "user_profile": self.get_user_profile(user_id),
            "relationship_state": self.ensure_relationship_state(user_id),
            "mio_self_state": self.ensure_mio_self_state(user_id),
            "recent_summary": self.get_latest_summary(session_id),
            "viewer_profile_memories": self.list_viewer_memories(user_id, limit=6),
            "preferences": self.list_preferences(user_id, limit=6),
            "stances": self.list_stances(user_id, limit=4),
        }

    def get_user_profile(self, user_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM user_profile WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return self._row_to_dict(row)

    def list_memories(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.list_all_memories(user_id, limit=limit)

    def list_all_memories(
        self,
        user_id: str,
        *,
        category: str | None = None,
        status: str = "active",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        normalized = self._normalize_category(category)
        if normalized in MEMORY_TABLES:
            if normalized == "viewer" and category in VIEWER_SUBCATEGORIES:
                return self.list_viewer_memories(user_id, limit=limit, status=status, viewer_category=category)
            return self._load_memory_kind(normalized, user_id=user_id, status=status, limit=limit)

        memories = []
        for kind in MEMORY_TABLES:
            memories.extend(self._load_memory_kind(kind, user_id=user_id, status=status, limit=limit))
        memories.sort(key=lambda item: item["last_seen_at"] or "", reverse=True)
        return memories[:limit]

    def list_viewer_memories(
        self,
        user_id: str,
        *,
        limit: int = 20,
        status: str = "active",
        viewer_category: str | None = None,
    ) -> list[dict[str, Any]]:
        extra_where = " AND user_id = ? AND status = ?"
        params: list[Any] = [user_id, status]
        if viewer_category:
            extra_where = " AND user_id = ? AND status = ? AND category = ?"
            params.append(viewer_category)
        params.append(limit)
        query = self._memory_query_for_kind("viewer") + extra_where + " ORDER BY last_seen_at DESC LIMIT ?"
        with self.lock:
            rows = self.connection.execute(query, tuple(params)).fetchall()
        return [self._map_memory(row) for row in rows]

    def list_preferences(self, user_id: str, *, limit: int = 20, status: str = "active") -> list[dict[str, Any]]:
        return self._load_memory_kind("preference", user_id=user_id, status=status, limit=limit)

    def list_stances(self, user_id: str, *, limit: int = 20, status: str = "active") -> list[dict[str, Any]]:
        return self._load_memory_kind("stance", user_id=user_id, status=status, limit=limit)

    def list_memories_for_index(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for kind in MEMORY_TABLES:
            records.extend(self._load_memory_kind(kind, user_id=None, status="active", limit=10000))
        return records

    def insert_memory(self, memory: dict[str, Any]) -> dict[str, Any]:
        kind = self._normalize_category(memory["kind"])
        if kind not in MEMORY_TABLES:
            raise ValueError(f"Unsupported memory kind: {memory['kind']}")

        payload_json = json.dumps(memory["payload"], ensure_ascii=False)
        with self.lock:
            if kind in {"episodic", "relationship"}:
                self.connection.execute(
                    f"""
                    INSERT INTO {MEMORY_TABLES[kind]} (
                      memory_id, user_id, title, payload_json, confidence, sensitivity, status,
                      source_turn_id, first_seen_at, last_seen_at, last_recalled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        memory["memory_id"],
                        memory["user_id"],
                        memory["title"],
                        payload_json,
                        memory["confidence"],
                        memory.get("sensitivity", "normal"),
                        memory["status"],
                        memory["source_turn_id"],
                        memory["first_seen_at"],
                        memory["last_seen_at"],
                        memory.get("last_recalled_at"),
                    ),
                )
            elif kind == "viewer":
                self.connection.execute(
                    """
                    INSERT INTO viewer_memory (
                      memory_id, user_id, category, title, payload_json, confidence, sensitivity, status,
                      source_turn_id, first_seen_at, last_seen_at, last_recalled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        memory["memory_id"],
                        memory["user_id"],
                        memory.get("category", "other"),
                        memory["title"],
                        payload_json,
                        memory["confidence"],
                        memory.get("sensitivity", "normal"),
                        memory["status"],
                        memory["source_turn_id"],
                        memory["first_seen_at"],
                        memory["last_seen_at"],
                        memory.get("last_recalled_at"),
                    ),
                )
            elif kind == "preference":
                self.connection.execute(
                    """
                    INSERT INTO user_preference (
                      memory_id, user_id, topic, polarity, title, payload_json, confidence, status,
                      source_turn_id, first_seen_at, last_seen_at, last_recalled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        memory["memory_id"],
                        memory["user_id"],
                        memory.get("topic") or memory["payload"].get("topic", memory["title"]),
                        memory.get("polarity") or memory["payload"].get("polarity", "like"),
                        memory["title"],
                        payload_json,
                        memory["confidence"],
                        memory["status"],
                        memory["source_turn_id"],
                        memory["first_seen_at"],
                        memory["last_seen_at"],
                        memory.get("last_recalled_at"),
                    ),
                )
            elif kind == "stance":
                self.connection.execute(
                    """
                    INSERT INTO user_stance (
                      memory_id, user_id, topic, title, payload_json, confidence, status, superseded_by,
                      source_turn_id, first_seen_at, last_seen_at, last_recalled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        memory["memory_id"],
                        memory["user_id"],
                        memory.get("topic") or memory["payload"].get("topic", "general"),
                        memory["title"],
                        payload_json,
                        memory["confidence"],
                        memory["status"],
                        memory.get("superseded_by"),
                        memory["source_turn_id"],
                        memory["first_seen_at"],
                        memory["last_seen_at"],
                        memory.get("last_recalled_at"),
                    ),
                )
            self.connection.commit()
        return memory

    def correct_memory(
        self,
        *,
        user_id: str,
        memory_id: str,
        title: str,
        payload: dict[str, Any],
        trace_id: str,
        source_turn_id: str,
    ) -> dict[str, Any] | None:
        existing = self.find_memory(user_id, memory_id)
        if not existing:
            return None

        self._update_memory_status(existing["kind"], existing["memory_id"], "superseded")
        replacement = {
            **existing,
            "memory_id": create_id("mem"),
            "title": title,
            "payload": payload,
            "status": "active",
            "source_turn_id": source_turn_id,
            "first_seen_at": now_iso(),
            "last_seen_at": now_iso(),
        }
        if existing["kind"] == "preference":
            replacement["topic"] = payload.get("topic", existing.get("topic"))
            replacement["polarity"] = payload.get("polarity", existing.get("polarity"))
        if existing["kind"] == "stance":
            replacement["topic"] = payload.get("topic", existing.get("topic"))
        self.insert_memory(replacement)
        self.add_audit_log(
            user_id=user_id,
            action="correct",
            actor="user",
            target_type=existing["kind"],
            target_id=existing["memory_id"],
            before_json=existing,
            after_json=replacement,
            trace_id=trace_id,
        )
        return replacement

    def delete_memory(self, *, user_id: str, memory_id: str, trace_id: str) -> dict[str, Any] | None:
        existing = self.find_memory(user_id, memory_id)
        if not existing:
            return None

        self._update_memory_status(existing["kind"], existing["memory_id"], "deleted")
        with self.lock:
            self.connection.execute(
                """
                UPDATE proactive_plan
                SET status = 'cancelled'
                WHERE user_id = ? AND source_turn_id = ? AND status = 'pending'
                """,
                (user_id, existing["source_turn_id"]),
            )
            self.connection.commit()

        deleted = {**existing, "status": "deleted"}
        self.add_audit_log(
            user_id=user_id,
            action="delete",
            actor="user",
            target_type=existing["kind"],
            target_id=existing["memory_id"],
            before_json=existing,
            after_json=deleted,
            trace_id=trace_id,
        )
        return deleted

    def find_memory(self, user_id: str, memory_id: str) -> dict[str, Any] | None:
        for kind in MEMORY_TABLES:
            query = self._memory_query_for_kind(kind) + " AND user_id = ? AND memory_id = ? LIMIT 1"
            with self.lock:
                row = self.connection.execute(query, (user_id, memory_id)).fetchone()
            if row:
                return self._map_memory(row)
        return None

    def touch_memory_recalls(self, hits: dict[str, list[dict[str, Any]]]) -> None:
        now = now_iso()
        for kind, items in hits.items():
            if kind not in MEMORY_TABLES:
                continue
            memory_ids = [item["metadata"].get("id") or item.get("id") for item in items if item.get("id") or item.get("metadata", {}).get("id")]
            if memory_ids:
                self._touch_memory_kind(kind, memory_ids, now)

    def create_proactive_plan(self, plan: dict[str, Any]) -> None:
        with self.lock:
            self.connection.execute(
                """
                INSERT INTO proactive_plan (
                  plan_id, user_id, session_id, source_turn_id, type, reason, due_at, score_snapshot_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan["plan_id"],
                    plan["user_id"],
                    plan["session_id"],
                    plan["source_turn_id"],
                    plan["type"],
                    plan["reason"],
                    plan["due_at"],
                    json.dumps(plan["score_snapshot"]),
                    plan["status"],
                    plan["created_at"],
                ),
            )
            self.connection.commit()

    def list_due_proactive_plans(self, until_iso: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.connection.execute(
                """
                SELECT *
                FROM proactive_plan
                WHERE status = 'pending' AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (until_iso,),
            ).fetchall()
        return [self._map_proactive_plan(row) for row in rows]

    def update_proactive_plan_status(self, plan_id: str, status: str) -> None:
        with self.lock:
            self.connection.execute(
                "UPDATE proactive_plan SET status = ? WHERE plan_id = ?",
                (status, plan_id),
            )
            self.connection.commit()

    def apply_relationship_delta(self, user_id: str, delta: dict[str, Any]) -> dict[str, Any]:
        current = self.ensure_relationship_state(user_id)
        updated = {
            **current,
            "affinity": _clamp(current["affinity"] + delta.get("affinity", 0), 0, 100),
            "trust": _clamp(current["trust"] + delta.get("trust", 0), 0, 100),
            "warmth": _clamp(current["warmth"] + delta.get("warmth", 0), 0, 100),
            "friction": _clamp(current["friction"] + delta.get("friction", 0), 0, 100),
            "stage": delta.get("stage", current["stage"]),
            "updated_at": now_iso(),
        }
        with self.lock:
            self.connection.execute(
                """
                UPDATE relationship_state
                SET affinity = ?, trust = ?, warmth = ?, friction = ?, stage = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    updated["affinity"],
                    updated["trust"],
                    updated["warmth"],
                    updated["friction"],
                    updated["stage"],
                    updated["updated_at"],
                    user_id,
                ),
            )
            self.connection.commit()
        return updated

    def ensure_relationship_state(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM relationship_state WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row:
                return self._map_relationship_state(row)

            created_at = now_iso()
            self.connection.execute(
                """
                INSERT INTO relationship_state (
                  user_id, affinity, trust, warmth, friction, stage, last_proactive_at, proactive_suppress_until, updated_at
                ) VALUES (?, 10, 10, 10, 0, 'initial_contact', NULL, NULL, ?)
                """,
                (user_id, created_at),
            )
            self.connection.commit()
            return {
                "user_id": user_id,
                "affinity": 10,
                "trust": 10,
                "warmth": 10,
                "friction": 0,
                "stage": "initial_contact",
                "last_proactive_at": None,
                "proactive_suppress_until": None,
                "updated_at": created_at,
            }

    def ensure_mio_self_state(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.connection.execute(
                "SELECT * FROM mio_self_state WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row:
                return self._map_mio_self_state(row)

            updated_at = now_iso()
            self.connection.execute(
                """
                INSERT INTO mio_self_state (
                  user_id, today_mood, diary_summary, pending_shares_json, topic_affinity_map_json, recent_relationship_view, updated_at
                ) VALUES (?, 'tsun_annoyed', '刚认识，还在观察你。', '[]', '{}', '关系还在建立中。', ?)
                """,
                (user_id, updated_at),
            )
            self.connection.commit()
            return {
                "user_id": user_id,
                "today_mood": "tsun_annoyed",
                "diary_summary": "刚认识，还在观察你。",
                "pending_shares": [],
                "topic_affinity_map": {},
                "recent_relationship_view": "关系还在建立中。",
                "updated_at": updated_at,
            }

    def get_latest_summary(self, session_id: str) -> str | None:
        with self.lock:
            row = self.connection.execute(
                """
                SELECT summary_text
                FROM session_summary
                WHERE session_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        return row["summary_text"] if row else None

    def list_recent_turn_pairs(self, user_id: str, limit: int = 8) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.connection.execute(
                """
                SELECT input_text, visible_reply_text, created_at
                FROM conversation_turn
                WHERE user_id = ? AND completed_at IS NOT NULL
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_audit_log(
        self,
        *,
        user_id: str,
        action: str,
        actor: str,
        target_type: str,
        target_id: str,
        before_json: Any,
        after_json: Any,
        trace_id: str,
    ) -> None:
        with self.lock:
            self.connection.execute(
                """
                INSERT INTO memory_audit_log (
                  audit_id, user_id, action, actor, target_type, target_id, before_json, after_json, trace_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    create_id("audit"),
                    user_id,
                    action,
                    actor,
                    target_type,
                    target_id,
                    json.dumps(before_json, ensure_ascii=False),
                    json.dumps(after_json, ensure_ascii=False),
                    trace_id,
                    now_iso(),
                ),
            )
            self.connection.commit()

    def list_audit_logs(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.connection.execute(
                """
                SELECT *
                FROM memory_audit_log
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def _load_memory_kind(
        self,
        kind: str,
        *,
        user_id: str | None,
        status: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        query = self._memory_query_for_kind(kind)
        params: list[Any] = []
        if user_id is not None:
            query += " AND user_id = ?"
            params.append(user_id)
        query += " AND status = ? ORDER BY last_seen_at DESC LIMIT ?"
        params.extend([status, limit])
        with self.lock:
            rows = self.connection.execute(query, tuple(params)).fetchall()
        return [self._map_memory(row) for row in rows]

    def _memory_query_for_kind(self, kind: str) -> str:
        if kind == "episodic":
            return (
                "SELECT 'episodic' AS kind, memory_id, user_id, title, payload_json, confidence, sensitivity, status, "
                "source_turn_id, first_seen_at, last_seen_at, last_recalled_at, "
                "NULL AS category, NULL AS topic, NULL AS polarity, NULL AS superseded_by "
                "FROM episodic_memory WHERE 1 = 1"
            )
        if kind == "relationship":
            return (
                "SELECT 'relationship' AS kind, memory_id, user_id, title, payload_json, confidence, sensitivity, status, "
                "source_turn_id, first_seen_at, last_seen_at, last_recalled_at, "
                "NULL AS category, NULL AS topic, NULL AS polarity, NULL AS superseded_by "
                "FROM relationship_memory WHERE 1 = 1"
            )
        if kind == "viewer":
            return (
                "SELECT 'viewer' AS kind, memory_id, user_id, title, payload_json, confidence, sensitivity, status, "
                "source_turn_id, first_seen_at, last_seen_at, last_recalled_at, "
                "category, NULL AS topic, NULL AS polarity, NULL AS superseded_by "
                "FROM viewer_memory WHERE 1 = 1"
            )
        if kind == "preference":
            return (
                "SELECT 'preference' AS kind, memory_id, user_id, title, payload_json, confidence, 'normal' AS sensitivity, status, "
                "source_turn_id, first_seen_at, last_seen_at, last_recalled_at, "
                "NULL AS category, topic, polarity, NULL AS superseded_by "
                "FROM user_preference WHERE 1 = 1"
            )
        if kind == "stance":
            return (
                "SELECT 'stance' AS kind, memory_id, user_id, title, payload_json, confidence, 'normal' AS sensitivity, status, "
                "source_turn_id, first_seen_at, last_seen_at, last_recalled_at, "
                "NULL AS category, topic, NULL AS polarity, superseded_by "
                "FROM user_stance WHERE 1 = 1"
            )
        raise ValueError(f"Unsupported memory kind: {kind}")

    def _touch_memory_kind(self, kind: str, memory_ids: list[str], recalled_at: str) -> None:
        placeholders = ",".join("?" for _ in memory_ids)
        table = MEMORY_TABLES[kind]
        with self.lock:
            self.connection.execute(
                f"UPDATE {table} SET last_recalled_at = ? WHERE memory_id IN ({placeholders})",
                (recalled_at, *memory_ids),
            )
            self.connection.commit()

    def _update_memory_status(self, kind: str, memory_id: str, status: str) -> None:
        table = MEMORY_TABLES[self._normalize_category(kind)]
        with self.lock:
            if kind == "stance" and status == "superseded":
                self.connection.execute(f"UPDATE {table} SET status = ?, superseded_by = 'pending' WHERE memory_id = ?", (status, memory_id))
            else:
                self.connection.execute(f"UPDATE {table} SET status = ? WHERE memory_id = ?", (status, memory_id))
            self.connection.commit()

    def _normalize_category(self, category: str | None) -> str | None:
        if category is None:
            return None
        if category in VIEWER_CATEGORY_ALIASES:
            return VIEWER_CATEGORY_ALIASES[category]
        if category in VIEWER_SUBCATEGORIES:
            return "viewer"
        return category

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row else None

    def _map_session(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "session_id": row["session_id"],
            "user_id": row["user_id"],
            "channel": row["channel"],
            "status": row["status"],
            "capabilities": _parse_json(row["capabilities_json"], {}),
            "started_at": row["started_at"],
            "last_active_at": row["last_active_at"],
        }

    def _map_memory(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = _parse_json(row["payload_json"], {})
        return {
            "memory_id": row["memory_id"],
            "user_id": row["user_id"],
            "kind": row["kind"],
            "title": row["title"],
            "payload": payload,
            "category": row["category"],
            "topic": row["topic"],
            "polarity": row["polarity"],
            "confidence": row["confidence"],
            "sensitivity": row["sensitivity"],
            "status": row["status"],
            "source_turn_id": row["source_turn_id"],
            "first_seen_at": row["first_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "last_recalled_at": row["last_recalled_at"],
            "superseded_by": row["superseded_by"],
        }

    def _map_relationship_state(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "affinity": row["affinity"],
            "trust": row["trust"],
            "warmth": row["warmth"],
            "friction": row["friction"],
            "stage": row["stage"],
            "last_proactive_at": row["last_proactive_at"],
            "proactive_suppress_until": row["proactive_suppress_until"],
            "updated_at": row["updated_at"],
        }

    def _map_mio_self_state(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "today_mood": row["today_mood"],
            "diary_summary": row["diary_summary"],
            "pending_shares": _parse_json(row["pending_shares_json"], []),
            "topic_affinity_map": _parse_json(row["topic_affinity_map_json"], {}),
            "recent_relationship_view": row["recent_relationship_view"],
            "updated_at": row["updated_at"],
        }

    def _map_proactive_plan(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "plan_id": row["plan_id"],
            "user_id": row["user_id"],
            "session_id": row["session_id"],
            "source_turn_id": row["source_turn_id"],
            "type": row["type"],
            "reason": row["reason"],
            "due_at": row["due_at"],
            "score_snapshot": _parse_json(row["score_snapshot_json"], {}),
            "status": row["status"],
            "created_at": row["created_at"],
        }
