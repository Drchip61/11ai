from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4


def create_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
