"""Offline licensing endpoints, feature-gate dependency, and Business audit export."""

from __future__ import annotations

import csv
import io
import os
import sys
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import get_active_db_path  # noqa: E402
from backend.licensing.validator import (  # noqa: E402
    LicenseTier,
    LicenseValidationError,
    activate_license,
    deactivate_license,
    get_license_status,
    has_feature,
)
from database.db import get_connection, get_vault_data_dir  # noqa: E402

router = APIRouter(tags=["license", "audit"])


class ActivateLicenseRequest(BaseModel):
    license_key: str = Field(..., min_length=10)


def require_feature(feature_name: str, recommended_tier: str = "PERSONAL_LIFETIME") -> Callable[[], None]:
    """FastAPI dependency returning HTTP 402 Payment Required when locked by tier."""

    def _checker() -> None:
        if not has_feature(feature_name):
            raise HTTPException(
                status_code=402,
                detail=(
                    f"Feature '{feature_name}' requires {recommended_tier} or higher. "
                    "Activate an offline lifetime license key in Settings (/settings). "
                    "Local quarantine safety and restore always remain FREE."
                ),
            )

    return _checker


@router.get("/api/license/status")
def license_status() -> dict[str, Any]:
    info = get_license_status()
    return {
        **info.to_dict(),
        "config": {
            "vault_data_dir": os.environ.get("VAULT_DATA_DIR") or str(get_vault_data_dir()),
            "default_quarantine_dir": os.environ.get("DEFAULT_QUARANTINE_DIR")
            or os.environ.get("RKS_QUARANTINE_ROOT")
            or "<drive_root>/.rks_vault_quarantine/",
            "cool_drive_path": os.environ.get("COOL_DRIVE_PATH")
            or os.environ.get("RKS_COOL_DRIVE_ROOT")
            or "",
        },
    }


@router.post("/api/license/activate")
def license_activate(payload: ActivateLicenseRequest) -> dict[str, Any]:
    try:
        info = activate_license(payload.license_key)
        return info.to_dict()
    except LicenseValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/license/deactivate")
def license_deactivate() -> dict[str, Any]:
    deactivated = deactivate_license()
    return {
        "deactivated": deactivated,
        **get_license_status().to_dict(),
    }


@router.get(
    "/api/audit/export",
    dependencies=[Depends(require_feature("audit_export", LicenseTier.BUSINESS_LIFETIME.value))],
)
def export_audit_log(
    format: Literal["json", "csv"] = Query(default="json"),
) -> Response:
    conn = get_connection(get_active_db_path())
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM decision_audit_log ORDER BY timestamp DESC, rowid DESC;"
            ).fetchall()
        ]
    finally:
        conn.close()

    if format == "csv":
        buf = io.StringIO()
        fieldnames = [
            "log_id", "entity_type", "entity_id", "action",
            "actor", "previous_state_json", "new_state_json", "timestamp",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in fieldnames})
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="rks_vault_audit_log.csv"'},
        )

    import json

    return Response(
        content=json.dumps({"count": len(rows), "items": rows}, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="rks_vault_audit_log.json"'},
    )
