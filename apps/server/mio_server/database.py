from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_profile (
  user_id TEXT PRIMARY KEY,
  display_name TEXT,
  timezone TEXT NOT NULL,
  language TEXT NOT NULL,
  age_band TEXT,
  job_or_school TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_session (
  session_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  channel TEXT NOT NULL,
  status TEXT NOT NULL,
  capabilities_json TEXT NOT NULL,
  started_at TEXT NOT NULL,
  last_active_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_turn (
  turn_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  trace_id TEXT NOT NULL,
  input_text TEXT NOT NULL,
  visible_reply_text TEXT,
  intent TEXT NOT NULL,
  user_emotion_json TEXT NOT NULL,
  need_search INTEGER NOT NULL,
  interrupted INTEGER NOT NULL,
  no_write INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  completed_at TEXT
);

CREATE TABLE IF NOT EXISTS session_summary (
  summary_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  summary_text TEXT NOT NULL,
  window_start_turn_id TEXT NOT NULL,
  window_end_turn_id TEXT NOT NULL,
  salience_score REAL NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodic_memory (
  memory_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  sensitivity TEXT NOT NULL,
  status TEXT NOT NULL,
  source_turn_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_recalled_at TEXT
);

CREATE TABLE IF NOT EXISTS relationship_memory (
  memory_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  sensitivity TEXT NOT NULL,
  status TEXT NOT NULL,
  source_turn_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_recalled_at TEXT
);

CREATE TABLE IF NOT EXISTS viewer_memory (
  memory_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  category TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  sensitivity TEXT NOT NULL,
  status TEXT NOT NULL,
  source_turn_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_recalled_at TEXT
);

CREATE TABLE IF NOT EXISTS user_preference (
  memory_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  topic TEXT NOT NULL,
  polarity TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  status TEXT NOT NULL,
  source_turn_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_recalled_at TEXT
);

CREATE TABLE IF NOT EXISTS user_stance (
  memory_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  topic TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  status TEXT NOT NULL,
  superseded_by TEXT,
  source_turn_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_recalled_at TEXT
);

CREATE TABLE IF NOT EXISTS relationship_state (
  user_id TEXT PRIMARY KEY,
  affinity INTEGER NOT NULL,
  trust INTEGER NOT NULL,
  warmth INTEGER NOT NULL,
  friction INTEGER NOT NULL,
  stage TEXT NOT NULL,
  last_proactive_at TEXT,
  proactive_suppress_until TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mio_self_state (
  user_id TEXT PRIMARY KEY,
  today_mood TEXT NOT NULL,
  diary_summary TEXT NOT NULL,
  pending_shares_json TEXT NOT NULL,
  topic_affinity_map_json TEXT NOT NULL,
  recent_relationship_view TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_plan (
  plan_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  source_turn_id TEXT NOT NULL,
  type TEXT NOT NULL,
  reason TEXT NOT NULL,
  due_at TEXT NOT NULL,
  score_snapshot_json TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_audit_log (
  audit_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  action TEXT NOT NULL,
  actor TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  trace_id TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_user ON conversation_session(user_id, last_active_at DESC);
CREATE INDEX IF NOT EXISTS idx_turn_session ON conversation_turn(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_epi_memory_user ON episodic_memory(user_id, status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_rel_memory_user ON relationship_memory(user_id, status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_viewer_memory_user ON viewer_memory(user_id, category, status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_preference_user ON user_preference(user_id, polarity, status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_preference_topic ON user_preference(user_id, topic, status);
CREATE INDEX IF NOT EXISTS idx_stance_user ON user_stance(user_id, topic, status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_proactive_user ON proactive_plan(user_id, status, due_at ASC);
"""


def create_database(database_path: Path) -> sqlite3.Connection:
    if database_path != Path(":memory:"):
      database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        ":memory:" if str(database_path) == ":memory:" else str(database_path),
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA_SQL)
    connection.commit()
    return connection
