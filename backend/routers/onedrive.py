"""Microsoft OneDrive optimizer & Cool Drive offload REST endpoints."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import get_active_db_path  # noqa: E402
from connectors.cool_drive.cloud_targets import AzureCoolTarget, OneLakeTarget  # noqa: E402
from connectors.cool_drive.offloader import (  # noqa: E402
    BaseCoolDrive,
    CoolDriveOffloader,
    LocalExternalDriveTarget,
)
from connectors.onedrive.client import OneDriveClient, build_onedrive_summary  # noqa: E402

router = APIRouter(prefix="/api/onedrive", tags=["onedrive"])

_state: dict[str, Any] = {
    "client": None,
    "last_scan_files": [],
    "cool_drive_root": None,
    "destination_type": "local",
}


def set_onedrive_client(client: Any | None) -> None:
    """Helper for tests or startup hooks to inject an OneDriveClient."""
    _state["client"] = client


def set_onedrive_cool_drive_root(root_path: str | Path | None) -> None:
    _state["cool_drive_root"] = str(root_path) if root_path else None


class OneDriveConnectRequest(BaseModel):
    client_id: str | None = None
    tenant_id: str | None = None
    client_secret: str | None = None
    cool_drive_root: str | None = None
    destination_type: Literal["local", "azure_cool", "onelake"] = "local"


class OneDriveOffloadApproveRequest(BaseModel):
    file_meta: dict[str, Any]
    user_confirmed: bool = False
    destination_type: Literal["local", "azure_cool", "onelake"] = "local"
    cool_drive_root: str | None = None
    actor: str = "user"


def _get_client() -> OneDriveClient:
    client = _state.get("client")
    if client is None:
        raise HTTPException(
            status_code=400,
            detail="Microsoft OneDrive is not connected. Call POST /api/onedrive/connect first.",
        )
    return client


def _resolve_target(destination_type: str, override_root: str | None = None) -> BaseCoolDrive:
    if destination_type == "azure_cool":
        return AzureCoolTarget()
    if destination_type == "onelake":
        return OneLakeTarget()
    root = (
        override_root
        or _state.get("cool_drive_root")
        or os.environ.get("COOL_DRIVE_PATH")
        or os.environ.get("RKS_COOL_DRIVE_ROOT")
    )
    if not root:
        raise HTTPException(status_code=400, detail="Cool Drive root path is not configured.")
    return LocalExternalDriveTarget(root)


@router.post("/connect")
def connect_onedrive(payload: OneDriveConnectRequest) -> dict[str, Any]:
    _state["destination_type"] = payload.destination_type
    if payload.cool_drive_root:
        _state["cool_drive_root"] = payload.cool_drive_root

    if _state.get("client") is not None and not payload.client_id:
        return {
            "connected": True,
            "destination_type": _state["destination_type"],
            "cool_drive_root": _state.get("cool_drive_root"),
        }

    try:
        client = OneDriveClient.from_msal(
            client_id=payload.client_id,
            tenant_id=payload.tenant_id,
            client_secret=payload.client_secret,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    _state["client"] = client
    return {
        "connected": True,
        "destination_type": _state["destination_type"],
        "cool_drive_root": _state.get("cool_drive_root"),
    }


@router.post("/scan")
def scan_onedrive() -> dict[str, Any]:
    client = _get_client()
    files = client.scan_metadata()
    _state["last_scan_files"] = files
    return {"scanned_count": len(files)}


@router.get("/report")
def get_onedrive_report(
    old_months: int = Query(default=12, ge=1, le=120),
    cold_months: int = Query(default=12, ge=1, le=120),
) -> dict[str, Any]:
    files = _state.get("last_scan_files") or []
    return build_onedrive_summary(files, old_months=old_months, cold_months=cold_months)


@router.post("/offload/approve")
def approve_onedrive_offload(payload: OneDriveOffloadApproveRequest) -> dict[str, Any]:
    if not payload.user_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Explicit user confirmation (user_confirmed=true) is required to offload.",
        )
    client = _get_client()
    target = _resolve_target(payload.destination_type, payload.cool_drive_root)
    offloader = CoolDriveOffloader(client, target, db_path=get_active_db_path())
    try:
        return offloader.offload_file(
            file_meta=payload.file_meta,
            user_confirmed=True,
            actor=payload.actor,
        )
    except IOError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc


@router.post("/offload/{offload_id}/restore")
def restore_onedrive_offload(
    offload_id: str,
    destination_type: Literal["local", "azure_cool", "onelake"] = "local",
    prefer_untrash: bool = True,
) -> dict[str, Any]:
    client = _get_client()
    target = _resolve_target(destination_type)
    offloader = CoolDriveOffloader(client, target, db_path=get_active_db_path())
    try:
        return offloader.restore_to_gdrive(offload_id=offload_id, prefer_untrash=prefer_untrash)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
