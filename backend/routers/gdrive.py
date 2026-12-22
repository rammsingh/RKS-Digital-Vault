"""Google Drive optimizer & Cool Drive offload REST endpoints."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import get_active_db_path  # noqa: E402
from connectors.cool_drive.offloader import CoolDriveOffloader, LocalExternalDriveTarget  # noqa: E402
from connectors.google_drive.client import (  # noqa: E402
    GoogleDriveClient,
    build_optimization_summary,
)

router = APIRouter(prefix="/api/gdrive", tags=["gdrive"])

# In-process session state for connected Drive client & latest metadata scan
_state: dict[str, Any] = {
    "client": None,
    "last_scan_files": [],
    "cool_drive_root": None,
}


def set_gdrive_client(client: Any | None) -> None:
    """Helper for tests or startup hooks to inject a GoogleDriveClient."""
    _state["client"] = client


def set_cool_drive_root(root_path: str | Path | None) -> None:
    _state["cool_drive_root"] = str(root_path) if root_path else None


class ConnectRequest(BaseModel):
    client_secrets_path: str | None = None
    token_path: str | None = None
    cool_drive_root: str | None = None


class OffloadApproveRequest(BaseModel):
    file_meta: dict[str, Any]
    user_confirmed: bool = False
    cool_drive_root: str | None = None
    actor: str = "user"


def _get_client() -> GoogleDriveClient:
    client = _state.get("client")
    if client is None:
        raise HTTPException(
            status_code=400,
            detail="Google Drive is not connected. Call POST /api/gdrive/connect first.",
        )
    return client


def _get_cool_target(override_root: str | None = None) -> LocalExternalDriveTarget:
    root = override_root or _state.get("cool_drive_root") or os.environ.get("RKS_COOL_DRIVE_ROOT")
    if not root:
        raise HTTPException(
            status_code=400,
            detail="Cool Drive root path is not configured.",
        )
    return LocalExternalDriveTarget(root)


@router.post("/connect")
def connect_gdrive(payload: ConnectRequest) -> dict[str, Any]:
    if payload.cool_drive_root:
        _state["cool_drive_root"] = payload.cool_drive_root

    if _state.get("client") is not None and not payload.client_secrets_path:
        return {"connected": True, "cool_drive_root": _state.get("cool_drive_root")}

    if not payload.client_secrets_path or not payload.token_path:
        raise HTTPException(
            status_code=400,
            detail="client_secrets_path and token_path are required to authenticate with Google Drive.",
        )

    try:
        client = GoogleDriveClient.from_oauth2(
            client_secrets_path=payload.client_secrets_path,
            token_path=payload.token_path,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    _state["client"] = client
    return {"connected": True, "cool_drive_root": _state.get("cool_drive_root")}


@router.post("/scan")
def scan_gdrive() -> dict[str, Any]:
    client = _get_client()
    files = client.scan_metadata()
    _state["last_scan_files"] = files
    return {"scanned_count": len(files)}


@router.get("/report")
def get_gdrive_report(
    old_months: int = Query(default=12, ge=1, le=120),
    cold_months: int = Query(default=12, ge=1, le=120),
) -> dict[str, Any]:
    files = _state.get("last_scan_files") or []
    return build_optimization_summary(files, old_months=old_months, cold_months=cold_months)


@router.post("/offload/approve")
def approve_gdrive_offload(payload: OffloadApproveRequest) -> dict[str, Any]:
    if not payload.user_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Explicit user confirmation (user_confirmed=true) is required to offload.",
        )
    client = _get_client()
    target = _get_cool_target(payload.cool_drive_root)
    offloader = CoolDriveOffloader(client, target, db_path=get_active_db_path())
    try:
        return offloader.offload_file(
            file_meta=payload.file_meta,
            user_confirmed=True,
            actor=payload.actor,
        )
    except IOError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/offload/{offload_id}/restore")
def restore_gdrive_offload(offload_id: str, prefer_untrash: bool = True) -> dict[str, Any]:
    client = _get_client()
    target = _get_cool_target()
    offloader = CoolDriveOffloader(client, target, db_path=get_active_db_path())
    try:
        return offloader.restore_to_gdrive(offload_id=offload_id, prefer_untrash=prefer_untrash)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
