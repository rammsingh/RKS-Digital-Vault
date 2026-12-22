"""SQLite database layer for RKS Digital Vault v0.2."""

from .db import (
    BATCH_SIZE,
    DEFAULT_APP_DIR_NAME,
    DEFAULT_DB_FILENAME,
    DEFAULT_THUMBNAIL_DIR_NAME,
    SCHEMA_PATH,
    batch_insert,
    batch_insert_files,
    get_connection,
    get_db_path,
    get_thumbnail_cache_dir,
    get_vault_data_dir,
    init_db,
    load_env_file,
    to_long_path,
)

__all__ = [
    "BATCH_SIZE",
    "DEFAULT_APP_DIR_NAME",
    "DEFAULT_DB_FILENAME",
    "DEFAULT_THUMBNAIL_DIR_NAME",
    "SCHEMA_PATH",
    "batch_insert",
    "batch_insert_files",
    "get_connection",
    "get_db_path",
    "get_thumbnail_cache_dir",
    "get_vault_data_dir",
    "init_db",
    "load_env_file",
    "to_long_path",
]
