"""Shared configuration, DB helpers, and audit utilities for FastAPI routers."""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from database.db import get_connection, get_db_path, init_db  # noqa: E402


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def get_active_db_path() -> Path:
    return init_db(db_path=get_db_path(), create_thumbnail_dir=True)


def get_active_quarantine_root() -> str | None:
    return os.environ.get("RKS_QUARANTINE_ROOT") or None


def write_audit_log(
    conn: Any,
    entity_type: str,
    entity_id: str,
    action: str,
    actor: str = "user",
    previous_state: dict[str, Any] | None = None,
    new_state: dict[str, Any] | None = None,
) -> str:
    log_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO decision_audit_log (
            log_id, entity_type, entity_id, action, actor,
            previous_state_json, new_state_json, timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            log_id,
            entity_type,
            entity_id,
            action,
            actor,
            json.dumps(previous_state) if previous_state is not None else None,
            json.dumps(new_state) if new_state is not None else None,
            utc_now_iso(),
        ),
    )
    return log_id


def parse_json_field(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None
