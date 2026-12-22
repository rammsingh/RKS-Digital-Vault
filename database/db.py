"""SQLite connection, configuration, schema initialization, and batch writer.

Follows AGENT_RULES.md:
- ZERO permanent file deletion anywhere in this module.
- Windows 11 long-path safety using ``\\\\?\\`` prefix when paths exceed 260 chars.
- SQLite runs in WAL mode (PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;).
- Single-writer pattern: main process commits results in 500-row batches.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Iterable, Mapping, Sequence

DEFAULT_APP_DIR_NAME = "RKS_Digital_Vault"
DEFAULT_DB_FILENAME = "vault.db"
DEFAULT_THUMBNAIL_DIR_NAME = "thumbnails"
BATCH_SIZE = 500
WINDOWS_MAX_PATH = 260

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

FILE_COLUMNS: tuple[str, ...] = (
    "file_id",
    "source_type",
    "file_path",
    "cloud_file_id",
    "file_size",
    "mtime_ns",
    "xxhash",
    "sha256",
    "phash_int",
    "width",
    "height",
    "format",
    "is_raw",
    "is_corrupt",
    "exif_json",
    "has_gps",
    "thumbnail_path",
    "viewed_at",
    "created_at",
)


def to_long_path(path: str | os.PathLike[str]) -> str:
    """Return a Windows extended-length path (``\\\\?\\``) when needed.

    On Windows, paths longer than 260 characters require the ``\\\\?\\`` prefix
    (or ``\\\\?\\UNC\\`` for network shares) to avoid Win32 MAX_PATH failures.
    """
    raw = os.fspath(path)
    if os.name != "nt":
        return raw

    if raw.startswith("\\\\?\\"):
        return raw

    abs_path = os.path.abspath(raw)
    if len(abs_path) < WINDOWS_MAX_PATH:
        return abs_path

    if abs_path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_path[2:]
    return "\\\\?\\" + abs_path


def load_env_file(env_path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Load key=value pairs from a ``.env`` file into ``os.environ`` if unset.

    Zero external dependencies required. Existing environment variables take
    precedence over values in the ``.env`` file.
    """
    target = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    loaded: dict[str, str] = {}
    if not target.is_file():
        return loaded

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            loaded[key] = value
            os.environ.setdefault(key, value)
    return loaded


def get_vault_data_dir(env_path: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the vault data directory (default: ``%LOCALAPPDATA%/RKS_Digital_Vault``)."""
    load_env_file(env_path)

    configured = os.environ.get("RKS_VAULT_DATA_DIR")
    if configured:
        return Path(os.path.expandvars(configured)).expanduser()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / DEFAULT_APP_DIR_NAME

    return Path.home() / "AppData" / "Local" / DEFAULT_APP_DIR_NAME


def get_db_path(
    db_path: str | os.PathLike[str] | None = None,
    env_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Resolve the SQLite database file path (configurable via ``.env``)."""
    if db_path is not None:
        return Path(os.path.expandvars(os.fspath(db_path))).expanduser()

    load_env_file(env_path)
    configured = os.environ.get("RKS_DB_PATH")
    if configured:
        return Path(os.path.expandvars(configured)).expanduser()

    return get_vault_data_dir(env_path) / DEFAULT_DB_FILENAME


def get_thumbnail_cache_dir(
    cache_dir: str | os.PathLike[str] | None = None,
    env_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Resolve the WebP thumbnail cache directory (configurable via ``.env``)."""
    if cache_dir is not None:
        return Path(os.path.expandvars(os.fspath(cache_dir))).expanduser()

    load_env_file(env_path)
    configured = os.environ.get("RKS_THUMBNAIL_CACHE_DIR")
    if configured:
        return Path(os.path.expandvars(configured)).expanduser()

    return get_vault_data_dir(env_path) / DEFAULT_THUMBNAIL_DIR_NAME


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    """Enforce WAL mode, NORMAL synchronization, foreign keys, and busy timeout."""
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")


def get_connection(
    db_path: str | os.PathLike[str] | None = None,
    env_path: str | os.PathLike[str] | None = None,
) -> sqlite3.Connection:
    """Open a SQLite connection configured per ``AGENT_RULES.md``."""
    resolved = get_db_path(db_path, env_path=env_path)
    os.makedirs(to_long_path(resolved.parent), exist_ok=True)

    conn = sqlite3.connect(to_long_path(resolved))
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn)
    return conn


def init_db(
    db_path: str | os.PathLike[str] | None = None,
    schema_path: str | os.PathLike[str] | None = None,
    create_thumbnail_dir: bool = True,
    env_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Initialize the SQLite database schema and optional thumbnail cache directory."""
    resolved_db = get_db_path(db_path, env_path=env_path)
    os.makedirs(to_long_path(resolved_db.parent), exist_ok=True)

    if create_thumbnail_dir:
        thumb_dir = get_thumbnail_cache_dir(env_path=env_path)
        os.makedirs(to_long_path(thumb_dir), exist_ok=True)

    resolved_schema = Path(schema_path) if schema_path is not None else SCHEMA_PATH
    schema_sql = resolved_schema.read_text(encoding="utf-8")

    conn = get_connection(resolved_db, env_path=env_path)
    try:
        conn.executescript(schema_sql)
        _apply_pragmas(conn)
        conn.commit()
    finally:
        conn.close()

    return resolved_db


def batch_insert(
    conn: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[object] | Mapping[str, object]],
    batch_size: int = BATCH_SIZE,
    or_replace: bool = False,
) -> int:
    """Insert rows in fixed-size transactions (default: 500-row batches).

    Implements the single-writer commit pattern for ``AGENT_RULES.md`` Rule 4.
    Accepts sequences matching ``columns`` or dicts keyed by column name.
    Returns the total number of rows processed and committed.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")
    if not columns:
        raise ValueError("columns must not be empty")

    col_list = ", ".join(columns)
    placeholders = ", ".join("?" for _ in columns)
    verb = "INSERT OR REPLACE" if or_replace else "INSERT"
    sql = f"{verb} INTO {table} ({col_list}) VALUES ({placeholders})"

    total = 0
    chunk: list[tuple[object, ...]] = []

    for row in rows:
        if isinstance(row, Mapping):
            chunk.append(tuple(row.get(col) for col in columns))
        else:
            chunk.append(tuple(row))

        if len(chunk) >= batch_size:
            conn.executemany(sql, chunk)
            conn.commit()
            total += len(chunk)
            chunk.clear()

    if chunk:
        conn.executemany(sql, chunk)
        conn.commit()
        total += len(chunk)

    return total


def batch_insert_files(
    conn: sqlite3.Connection,
    file_rows: Iterable[Mapping[str, object]],
    batch_size: int = BATCH_SIZE,
    or_replace: bool = True,
) -> int:
    """Batch-insert worker file scan records into ``files`` in 500-row commits."""
    columns = tuple(c for c in FILE_COLUMNS if c != "created_at")
    defaults = {"file_size": 0, "is_raw": 0, "is_corrupt": 0, "has_gps": 0}

    def _with_defaults() -> Iterable[dict[str, object]]:
        for row in file_rows:
            merged = dict(defaults)
            merged.update(row)
            yield merged

    return batch_insert(
        conn=conn,
        table="files",
        columns=columns,
        rows=_with_defaults(),
        batch_size=batch_size,
        or_replace=or_replace,
    )
