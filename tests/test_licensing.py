"""Unit tests for offline Ed25519 lifetime licensing, tier gating, and audit export."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
for p in (str(PROJECT_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend.licensing.validator import (  # noqa: E402
    LicenseTier,
    LicenseValidationError,
    activate_license,
    get_license_status,
    has_feature,
    verify_license_key,
)
from backend.main import create_app  # noqa: E402
from database.db import get_connection, init_db  # noqa: E402
import generate_license  # noqa: E402
from quarantine.manager import QuarantineManager  # noqa: E402


def test_ed25519_valid_signature_and_tampered_rejection() -> None:
    priv_b64, pub_b64 = generate_license.generate_keypair()
    key = generate_license.sign_license(
        priv_b64,
        customer_name="RKS Customer",
        email="buyer@example.com",
        tier="PERSONAL_LIFETIME",
        issued_at="2026-12-22T00:00:00Z",
    )

    info = verify_license_key(key, public_key_b64=pub_b64)
    assert info.valid is True
    assert info.tier == LicenseTier.PERSONAL_LIFETIME
    assert info.customer_name == "RKS Customer"
    assert info.email == "buyer@example.com"

    # Tamper payload to upgrade tier from PERSONAL_LIFETIME -> BUSINESS_LIFETIME
    prefix, payload_b64, sig_b64 = key.split(".")
    pad = "=" * (-len(payload_b64) % 4)
    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + pad).decode("utf-8"))
    payload["tier"] = "BUSINESS_LIFETIME"
    tampered_payload = (
        base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        .rstrip(b"=")
        .decode("ascii")
    )
    tampered_key = f"{prefix}.{tampered_payload}.{sig_b64}"

    with pytest.raises(LicenseValidationError, match="signature"):
        verify_license_key(tampered_key, public_key_b64=pub_b64)


def test_api_tier_gating_audit_export_and_free_quarantine_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priv_b64, pub_b64 = generate_license.generate_keypair()
    data_dir = tmp_path / "vault_data"
    db_path = data_dir / "vault.db"
    license_path = data_dir / "license.key"
    q_root = tmp_path / ".rks_vault_quarantine"

    monkeypatch.setenv("RKS_VAULT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("RKS_DB_PATH", str(db_path))
    monkeypatch.setenv("RKS_LICENSE_PATH", str(license_path))
    monkeypatch.setenv("RKS_LICENSE_PUBLIC_KEY", pub_b64)
    monkeypatch.setenv("RKS_QUARANTINE_ROOT", str(q_root))

    init_db(db_path, create_thumbnail_dir=False)
    client = TestClient(create_app())

    # 1. Default status is FREE; Business audit export returns HTTP 402
    assert client.get("/api/license/status").json()["tier"] == "FREE"
    r_locked = client.get("/api/audit/export?format=csv")
    assert r_locked.status_code == 402
    assert "BUSINESS_LIFETIME" in r_locked.json()["detail"]

    # 2. FREE tier MUST ALWAYS be able to quarantine & restore files
    photo = tmp_path / "safe.jpg"
    photo.write_bytes(b"ALWAYS_RESTORABLE")
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO files (file_id, source_type, file_path, file_size) VALUES ('f-free', 'LOCAL', ?, ?);",
            (str(photo), photo.stat().st_size),
        )
        conn.commit()
    finally:
        conn.close()

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    q_res = mgr.quarantine_file("f-free")
    r_restore = client.post(f"/api/quarantine/{q_res['batch_id']}/restore")
    assert r_restore.status_code == 200
    assert r_restore.json()["status"] == "RESTORED"
    assert photo.read_bytes() == b"ALWAYS_RESTORABLE"

    # 3. Activate PERSONAL_LIFETIME -> still HTTP 402 on Business audit export
    personal_key = generate_license.sign_license(priv_b64, "Alice", "alice@example.com", "PERSONAL_LIFETIME")
    assert client.post("/api/license/activate", json={"license_key": personal_key}).status_code == 200
    assert has_feature("video_duplicates") is True
    assert has_feature("audit_export") is False
    assert client.get("/api/audit/export?format=json").status_code == 402

    # 4. Activate BUSINESS_LIFETIME -> audit export succeeds in both CSV & JSON
    biz_key = generate_license.sign_license(priv_b64, "Acme Corp", "it@acme.com", "BUSINESS_LIFETIME")
    assert client.post("/api/license/activate", json={"license_key": biz_key}).status_code == 200
    r_csv = client.get("/api/audit/export?format=csv")
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]
    assert "QUARANTINE_MOVED" in r_csv.text

    r_json = client.get("/api/audit/export?format=json")
    assert r_json.status_code == 200
    assert r_json.json()["count"] >= 1

    # 5. Deactivate falls back cleanly to FREE (zero permanent deletes)
    assert client.post("/api/license/deactivate").json()["tier"] == "FREE"
    assert get_license_status().tier == LicenseTier.FREE
