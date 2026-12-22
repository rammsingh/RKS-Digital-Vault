"""Google Drive API v3 metadata scanner & storage optimizer.

Follows AGENT_RULES.md:
- Metadata-only scanning (no file downloads during scan).
- NEVER permanently deletes Google Drive files; uses ``trashed=True`` only.
"""

from __future__ import annotations

import io
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import to_long_path  # noqa: E402

SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/drive",)
DRIVE_FIELDS = (
    "nextPageToken, "
    "files(id, name, size, md5Checksum, modifiedTime, viewedByMeTime, mimeType, parents)"
)
COLD_FILE_MIN_BYTES = 50 * 1024 * 1024  # 50 MB
BYTES_PER_GB = 1024 ** 3


def _parse_iso_time(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def categorize_candidates(
    files: Sequence[dict[str, Any]],
    old_months: int = 12,
    cold_months: int = 12,
    cold_min_bytes: int = COLD_FILE_MIN_BYTES,
    now: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Categorize Google Drive file metadata into optimization candidates.

    Categories:
    - ``exact_duplicates``: non-empty matching ``md5Checksum`` (duplicate copies
      beyond the oldest/primary kept copy).
    - ``old_files``: ``modifiedTime`` older than ``old_months``.
    - ``cold_files``: ``viewedByMeTime`` older than ``cold_months`` AND
      ``size > cold_min_bytes`` (default 50 MB).
    """
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    old_cutoff = ref_now - timedelta(days=old_months * 30)
    cold_cutoff = ref_now - timedelta(days=cold_months * 30)

    # 1. Exact duplicates by md5Checksum
    by_md5: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        md5 = f.get("md5Checksum")
        if md5:
            by_md5[str(md5).lower()].append(f)

    exact_duplicates: list[dict[str, Any]] = []
    for md5, group in by_md5.items():
        if len(group) < 2:
            continue
        # Keep the earliest-modified copy as primary; remaining are duplicate candidates
        sorted_group = sorted(
            group,
            key=lambda x: _parse_iso_time(x.get("modifiedTime")) or datetime.max.replace(tzinfo=timezone.utc),
        )
        for dup in sorted_group[1:]:
            exact_duplicates.append(
                {
                    **dup,
                    "size_bytes": _safe_int(dup.get("size")),
                    "duplicate_of_id": sorted_group[0].get("id"),
                    "category": "EXACT_DUPLICATE",
                }
            )

    # 2. Old files & 3. Less-used / Cold files
    old_files: list[dict[str, Any]] = []
    cold_files: list[dict[str, Any]] = []
    for f in files:
        size_bytes = _safe_int(f.get("size"))
        mod_dt = _parse_iso_time(f.get("modifiedTime"))
        viewed_dt = _parse_iso_time(f.get("viewedByMeTime"))

        if mod_dt is not None and mod_dt < old_cutoff:
            old_files.append({**f, "size_bytes": size_bytes, "category": "OLD_FILE"})

        if viewed_dt is not None and viewed_dt < cold_cutoff and size_bytes > cold_min_bytes:
            cold_files.append({**f, "size_bytes": size_bytes, "category": "COLD_FILE"})

    return {
        "exact_duplicates": exact_duplicates,
        "old_files": old_files,
        "cold_files": cold_files,
    }


def build_optimization_summary(
    files: Sequence[dict[str, Any]],
    old_months: int = 12,
    cold_months: int = 12,
    cold_min_bytes: int = COLD_FILE_MIN_BYTES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Generate a Storage Optimization Summary with recoverable GB per category."""
    cats = categorize_candidates(
        files,
        old_months=old_months,
        cold_months=cold_months,
        cold_min_bytes=cold_min_bytes,
        now=now,
    )

    def _stats(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
        total_bytes = sum(_safe_int(i.get("size_bytes", i.get("size"))) for i in items)
        return {
            "count": len(items),
            "bytes": total_bytes,
            "gb": round(total_bytes / BYTES_PER_GB, 4),
        }

    # Unique deduplicated recoverable bytes across all categories
    unique_items: dict[str, int] = {}
    for bucket in cats.values():
        for item in bucket:
            fid = str(item.get("id"))
            unique_items[fid] = _safe_int(item.get("size_bytes", item.get("size")))
    unique_bytes = sum(unique_items.values())

    return {
        "total_scanned_files": len(files),
        "old_months_threshold": old_months,
        "cold_months_threshold": cold_months,
        "cold_min_bytes": cold_min_bytes,
        "categories": {
            "exact_duplicates": _stats(cats["exact_duplicates"]),
            "old_files": _stats(cats["old_files"]),
            "cold_files": _stats(cats["cold_files"]),
        },
        "total_unique_recoverable_bytes": unique_bytes,
        "total_unique_recoverable_gb": round(unique_bytes / BYTES_PER_GB, 4),
        "candidates": cats,
    }


class GoogleDriveClient:
    """Google Drive API v3 wrapper supporting OAuth2 and mock injection for tests."""

    def __init__(self, service: Any | None = None) -> None:
        self.service = service

    @classmethod
    def from_oauth2(
        cls,
        client_secrets_path: str | os.PathLike[str],
        token_path: str | os.PathLike[str],
        scopes: Sequence[str] = SCOPES,
    ) -> GoogleDriveClient:
        """Authenticate via OAuth2 InstalledAppFlow and build a Drive v3 client."""
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError(
                "Google Drive SDK packages are not installed. "
                "Install google-api-python-client and google-auth-oauthlib."
            ) from exc

        token_file = Path(token_path)
        creds = None
        if token_file.is_file():
            creds = Credentials.from_authorized_user_file(str(token_file), list(scopes))

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(client_secrets_path), list(scopes)
                )
                creds = flow.run_local_server(port=0)
            token_file.parent.mkdir(parents=True, exist_ok=True)
            token_file.write_text(creds.to_json(), encoding="utf-8")

        service = build("drive", "v3", credentials=creds)
        return cls(service=service)

    def _require_service(self) -> Any:
        if self.service is None:
            raise RuntimeError("GoogleDriveClient is not authenticated (service is None).")
        return self.service

    def scan_metadata(
        self,
        page_size: int = 1000,
        query: str = "trashed = false and mimeType != 'application/vnd.google-apps.folder'",
    ) -> list[dict[str, Any]]:
        """Metadata-only scan of Google Drive files (zero file downloads)."""
        service = self._require_service()
        results: list[dict[str, Any]] = []
        page_token: str | None = None

        while True:
            resp = (
                service.files()
                .list(
                    q=query,
                    pageSize=page_size,
                    fields=DRIVE_FIELDS,
                    pageToken=page_token,
                )
                .execute()
            )
            results.extend(resp.get("files", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        return results

    def download_file(self, file_id: str, dest_path: str | os.PathLike[str]) -> Path:
        """Download a Google Drive file's media bytes to ``dest_path``."""
        service = self._require_service()
        dest = Path(os.fspath(dest_path))
        os.makedirs(to_long_path(dest.parent), exist_ok=True)

        request = service.files().get_media(fileId=file_id)
        data: bytes
        if isinstance(request, (bytes, bytearray)):
            data = bytes(request)
        elif hasattr(request, "execute"):
            data = request.execute()
        else:
            from googleapiclient.http import MediaIoBaseDownload

            buf = io.BytesIO()
            downloader = MediaIoBaseDownload(buf, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            data = buf.getvalue()

        with open(to_long_path(dest), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return dest

    def trash_file(self, file_id: str) -> dict[str, Any]:
        """Move a Google Drive file to Trash (``trashed=true``; NEVER permanent delete)."""
        service = self._require_service()
        return (
            service.files()
            .update(fileId=file_id, body={"trashed": True})
            .execute()
        )

    def untrash_file(self, file_id: str) -> dict[str, Any]:
        """Restore a Google Drive file from Trash (``trashed=false``)."""
        service = self._require_service()
        return (
            service.files()
            .update(fileId=file_id, body={"trashed": False})
            .execute()
        )

    def upload_file(
        self,
        local_path: str | os.PathLike[str],
        name: str,
        mime_type: str = "application/octet-stream",
        parents: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Upload a local file back to Google Drive."""
        service = self._require_service()
        body: dict[str, Any] = {"name": name}
        if parents:
            body["parents"] = list(parents)
        return (
            service.files()
            .create(body=body, media_body=str(local_path), fields="id, name, md5Checksum")
            .execute()
        )
