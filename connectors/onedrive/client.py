"""Microsoft OneDrive Optimizer using Microsoft Graph API v1.0 (MSAL).

Follows AGENT_RULES.md:
- Metadata-only scanning (zero file downloads during scan).
- Safe Space Freeing: moves to OneDrive Recycle Bin ONLY after verified offload
  to Cool Drive and audit log write. NEVER calls ``permanentDelete`` APIs.
"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import to_long_path  # noqa: E402

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
SCOPES: tuple[str, ...] = ("Files.ReadWrite", "User.Read")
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


def _extract_hash(item: dict[str, Any]) -> tuple[str | None, str | None]:
    file_obj = item.get("file") or {}
    hashes = file_obj.get("hashes") or {}
    sha256 = hashes.get("sha256Hash") or item.get("sha256Hash")
    qxor = hashes.get("quickXorHash") or item.get("quickXorHash")
    return (
        str(sha256).lower() if sha256 else None,
        str(qxor) if qxor else None,
    )


def categorize_onedrive_candidates(
    files: Sequence[dict[str, Any]],
    old_months: int = 12,
    cold_months: int = 12,
    cold_min_bytes: int = COLD_FILE_MIN_BYTES,
    now: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Categorize OneDrive metadata into duplicates, old files, and large/cold files."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    old_cutoff = ref_now - timedelta(days=old_months * 30)
    cold_cutoff = ref_now - timedelta(days=cold_months * 30)

    # 1. Exact duplicates by sha256Hash (preferred) or quickXorHash fallback
    by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        sha256, qxor = _extract_hash(f)
        key = f"sha256:{sha256}" if sha256 else (f"qxor:{qxor}" if qxor else None)
        if key:
            by_hash[key].append(f)

    exact_duplicates: list[dict[str, Any]] = []
    for _key, group in by_hash.items():
        if len(group) < 2:
            continue
        sorted_group = sorted(
            group,
            key=lambda x: _parse_iso_time(x.get("lastModifiedDateTime"))
            or datetime.max.replace(tzinfo=timezone.utc),
        )
        for dup in sorted_group[1:]:
            sha256, qxor = _extract_hash(dup)
            exact_duplicates.append(
                {
                    **dup,
                    "size_bytes": _safe_int(dup.get("size")),
                    "sha256_hash": sha256,
                    "quick_xor_hash": qxor,
                    "duplicate_of_id": sorted_group[0].get("id"),
                    "category": "EXACT_DUPLICATE",
                }
            )

    # 2. Old files & 3. Large / Less-Used files
    old_files: list[dict[str, Any]] = []
    cold_files: list[dict[str, Any]] = []
    for f in files:
        size_bytes = _safe_int(f.get("size"))
        mod_dt = _parse_iso_time(f.get("lastModifiedDateTime"))
        if mod_dt is not None and mod_dt < old_cutoff:
            old_files.append({**f, "size_bytes": size_bytes, "category": "OLD_FILE"})
        if mod_dt is not None and mod_dt < cold_cutoff and size_bytes > cold_min_bytes:
            cold_files.append({**f, "size_bytes": size_bytes, "category": "COLD_FILE"})

    return {
        "exact_duplicates": exact_duplicates,
        "old_files": old_files,
        "cold_files": cold_files,
    }


def build_onedrive_summary(
    files: Sequence[dict[str, Any]],
    old_months: int = 12,
    cold_months: int = 12,
    cold_min_bytes: int = COLD_FILE_MIN_BYTES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Generate a Storage Optimization Summary with recoverable GB per category."""
    cats = categorize_onedrive_candidates(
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

    unique_items: dict[str, int] = {}
    for bucket in cats.values():
        for item in bucket:
            unique_items[str(item.get("id"))] = _safe_int(item.get("size_bytes", item.get("size")))
    unique_bytes = sum(unique_items.values())

    return {
        "provider": "ONEDRIVE",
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


class OneDriveClient:
    """Microsoft Graph API v1.0 wrapper supporting MSAL OAuth2 and mock injection."""

    def __init__(
        self,
        access_token: str | None = None,
        request_fn: Callable[..., dict[str, Any]] | None = None,
        download_fn: Callable[[str], bytes] | None = None,
    ) -> None:
        self.access_token = access_token
        self._request_fn = request_fn
        self._download_fn = download_fn

    @classmethod
    def from_msal(
        cls,
        client_id: str | None = None,
        tenant_id: str | None = None,
        client_secret: str | None = None,
        scopes: Sequence[str] = SCOPES,
    ) -> OneDriveClient:
        """Authenticate via MSAL (lazy import) using parameters or ``.env`` variables."""
        cid = client_id or os.environ.get("MS_CLIENT_ID")
        tid = tenant_id or os.environ.get("MS_TENANT_ID") or "common"
        secret = client_secret or os.environ.get("MS_CLIENT_SECRET")

        if not cid:
            raise RuntimeError("MS_CLIENT_ID is required to authenticate with Microsoft OneDrive.")

        try:
            import msal
        except ImportError as exc:
            raise RuntimeError(
                "MSAL is not installed. Install optional package: pip install msal"
            ) from exc

        authority = f"https://login.microsoftonline.com/{tid}"
        if secret:
            app = msal.ConfidentialClientApplication(cid, authority=authority, client_credential=secret)
            token_result = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
        else:
            app = msal.PublicClientApplication(cid, authority=authority)
            token_result = app.acquire_token_interactive(scopes=list(scopes))

        token = token_result.get("access_token") if isinstance(token_result, dict) else None
        if not token:
            err = token_result.get("error_description") if isinstance(token_result, dict) else "unknown_error"
            raise RuntimeError(f"OneDrive MSAL authentication failed: {err}")

        return cls(access_token=token)

    def _call_graph(self, method: str, url: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._request_fn is not None:
            return self._request_fn(method, url, json_body=json_body)
        if not self.access_token:
            raise RuntimeError("OneDriveClient is not authenticated (access_token is None).")

        import httpx

        headers = {"Authorization": f"Bearer {self.access_token}"}
        with httpx.Client(timeout=30.0) as client:
            resp = client.request(method, url, headers=headers, json=json_body)
            resp.raise_for_status()
            return resp.json() if resp.content else {}

    def scan_metadata(self, top: int = 200) -> list[dict[str, Any]]:
        """Metadata-only OneDrive scan (no file downloads during scan)."""
        select_fields = "id,name,size,lastModifiedDateTime,file,parentReference,folder"
        url: str | None = f"{GRAPH_BASE_URL}/me/drive/root/children?$top={top}&$select={select_fields}"
        results: list[dict[str, Any]] = []

        while url:
            data = self._call_graph("GET", url)
            for item in data.get("value", []):
                if item.get("folder"):
                    continue
                results.append(item)
            url = data.get("@odata.nextLink")

        return results

    def download_file(self, file_id: str, dest_path: str | os.PathLike[str]) -> Path:
        """Download OneDrive item bytes to ``dest_path``."""
        dest = Path(os.fspath(dest_path))
        os.makedirs(to_long_path(dest.parent), exist_ok=True)

        if self._download_fn is not None:
            content = self._download_fn(file_id)
        else:
            if not self.access_token:
                raise RuntimeError("OneDriveClient is not authenticated (access_token is None).")
            import httpx

            url = f"{GRAPH_BASE_URL}/me/drive/items/{file_id}/content"
            headers = {"Authorization": f"Bearer {self.access_token}"}
            with httpx.Client(timeout=60.0, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
                content = resp.content

        with open(to_long_path(dest), "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        return dest

    def trash_file(self, file_id: str) -> dict[str, Any]:
        """Move OneDrive item to Recycle Bin (DELETE moves to Recycle Bin; NEVER permanentDelete)."""
        url = f"{GRAPH_BASE_URL}/me/drive/items/{file_id}"
        return self._call_graph("DELETE", url)

    def untrash_file(self, file_id: str) -> dict[str, Any]:
        """Restore OneDrive item from Recycle Bin via Graph API ``restore`` action."""
        url = f"{GRAPH_BASE_URL}/me/drive/items/{file_id}/restore"
        return self._call_graph("POST", url, json_body={})

    def upload_file(self, local_path: str | os.PathLike[str], name: str) -> dict[str, Any]:
        """Upload a file back to OneDrive root."""
        url = f"{GRAPH_BASE_URL}/me/drive/root:/{name}:/content"
        return self._call_graph("PUT", url, json_body={"local_path": str(local_path), "name": name})
