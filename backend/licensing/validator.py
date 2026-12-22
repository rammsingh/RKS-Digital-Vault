"""Offline-capable Ed25519 cryptographic lifetime license validator.

License key format (portable single-line string):
    ``RKSV1.<base64url(payload_json)>.<base64url(ed25519_signature)>``

Payload JSON fields:
    - ``customer_name``
    - ``email``
    - ``tier`` (``FREE`` | ``PERSONAL_LIFETIME`` | ``BUSINESS_LIFETIME``)
    - ``issued_at`` (ISO-8601 UTC timestamp)

Zero phone-home calls: signature verification runs 100% offline.
Quarantine restore and basic local safety are ALWAYS free and unrestricted.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import get_vault_data_dir, to_long_path  # noqa: E402

LICENSE_PREFIX = "RKSV1"
LICENSE_FILENAME = "license.key"

# Default public key placeholder (override via RKS_LICENSE_PUBLIC_KEY env var for production)
DEFAULT_PUBLIC_KEY_B64 = ""


class LicenseTier(str, Enum):
    FREE = "FREE"
    PERSONAL_LIFETIME = "PERSONAL_LIFETIME"
    BUSINESS_LIFETIME = "BUSINESS_LIFETIME"


TIER_FEATURES: dict[LicenseTier, frozenset[str]] = {
    LicenseTier.FREE: frozenset(
        {
            "local_scan_basic",       # up to 5,000 files
            "local_quarantine",       # ALWAYS free
            "quarantine_restore",     # ALWAYS free
            "duplicate_review_basic",
        }
    ),
    LicenseTier.PERSONAL_LIFETIME: frozenset(
        {
            "local_scan_basic",
            "local_scan_unlimited",
            "local_quarantine",
            "quarantine_restore",
            "duplicate_review_basic",
            "video_duplicates",
            "deep_ai_openclip",
            "gdrive_optimizer",
            "onedrive_optimizer",
            "local_cool_drive",
        }
    ),
    LicenseTier.BUSINESS_LIFETIME: frozenset(
        {
            "local_scan_basic",
            "local_scan_unlimited",
            "local_quarantine",
            "quarantine_restore",
            "duplicate_review_basic",
            "video_duplicates",
            "deep_ai_openclip",
            "gdrive_optimizer",
            "onedrive_optimizer",
            "local_cool_drive",
            "azure_cool_tier",
            "onelake_target",
            "audit_export",
        }
    ),
}

FREE_MAX_FILES = 5000


class LicenseValidationError(ValueError):
    """Raised when a license key is malformed, tampered, or fails signature check."""


@dataclass(frozen=True)
class LicenseInfo:
    tier: LicenseTier
    customer_name: str | None = None
    email: str | None = None
    issued_at: str | None = None
    valid: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier.value,
            "customer_name": self.customer_name,
            "email": self.email,
            "issued_at": self.issued_at,
            "valid": self.valid,
            "features": sorted(TIER_FEATURES[self.tier]),
            "max_local_files": None if self.tier != LicenseTier.FREE else FREE_MAX_FILES,
        }


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def get_license_path(license_path: str | os.PathLike[str] | None = None) -> Path:
    if license_path is not None:
        return Path(os.fspath(license_path))
    override = os.environ.get("RKS_LICENSE_PATH")
    if override:
        return Path(override)
    return get_vault_data_dir() / LICENSE_FILENAME


def _resolve_public_key(public_key_b64: str | None = None) -> Ed25519PublicKey:
    b64 = public_key_b64 or os.environ.get("RKS_LICENSE_PUBLIC_KEY") or DEFAULT_PUBLIC_KEY_B64
    if not b64:
        raise LicenseValidationError(
            "No Ed25519 public key configured (set RKS_LICENSE_PUBLIC_KEY)."
        )
    raw = base64.b64decode(b64)
    return Ed25519PublicKey.from_public_bytes(raw)


def verify_license_key(
    license_key: str,
    public_key_b64: str | None = None,
) -> LicenseInfo:
    """Verify an Ed25519-signed offline license key string."""
    parts = (license_key or "").strip().split(".")
    if len(parts) != 3 or parts[0] != LICENSE_PREFIX:
        raise LicenseValidationError("Invalid license key format (expected RKSV1.<payload>.<sig>).")

    payload_b64, sig_b64 = parts[1], parts[2]
    try:
        payload_bytes = _b64url_decode(payload_b64)
        sig_bytes = _b64url_decode(sig_b64)
    except Exception as exc:
        raise LicenseValidationError("License key encoding is corrupted.") from exc

    pub_key = _resolve_public_key(public_key_b64)
    try:
        pub_key.verify(sig_bytes, payload_bytes)
    except InvalidSignature as exc:
        raise LicenseValidationError("License signature verification failed (key may be tampered).") from exc

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
        tier = LicenseTier(str(payload["tier"]))
    except Exception as exc:
        raise LicenseValidationError("License payload is invalid or contains an unknown tier.") from exc

    return LicenseInfo(
        tier=tier,
        customer_name=payload.get("customer_name"),
        email=payload.get("email"),
        issued_at=payload.get("issued_at"),
        valid=True,
    )


def activate_license(
    license_key: str,
    license_path: str | os.PathLike[str] | None = None,
    public_key_b64: str | None = None,
) -> LicenseInfo:
    """Verify and store an activated license key in ``%LOCALAPPDATA%/RKS_Digital_Vault/license.key``."""
    info = verify_license_key(license_key, public_key_b64=public_key_b64)
    target = get_license_path(license_path)
    os.makedirs(to_long_path(target.parent), exist_ok=True)
    tmp_path = target.with_suffix(".key.tmp")
    with open(to_long_path(tmp_path), "w", encoding="utf-8") as f:
        f.write(license_key.strip())
        f.flush()
        os.fsync(f.fileno())
    os.replace(to_long_path(tmp_path), to_long_path(target))
    return info


def deactivate_license(license_path: str | os.PathLike[str] | None = None) -> bool:
    """Deactivate the stored license by overwriting it with an empty marker (zero permanent deletes)."""
    target = get_license_path(license_path)
    if not os.path.isfile(to_long_path(target)):
        return False
    tmp_path = target.with_suffix(".key.tmp")
    with open(to_long_path(tmp_path), "w", encoding="utf-8") as f:
        f.write("")
        f.flush()
        os.fsync(f.fileno())
    os.replace(to_long_path(tmp_path), to_long_path(target))
    return True


def get_license_status(
    license_path: str | os.PathLike[str] | None = None,
    public_key_b64: str | None = None,
) -> LicenseInfo:
    """Return active license info; falls back cleanly to ``FREE`` if missing or deactivated."""
    target = get_license_path(license_path)
    if not os.path.isfile(to_long_path(target)):
        return LicenseInfo(tier=LicenseTier.FREE, valid=True)

    raw_key = Path(to_long_path(target)).read_text(encoding="utf-8").strip()
    if not raw_key:
        return LicenseInfo(tier=LicenseTier.FREE, valid=True)

    try:
        return verify_license_key(raw_key, public_key_b64=public_key_b64)
    except LicenseValidationError:
        return LicenseInfo(tier=LicenseTier.FREE, valid=False)


def has_feature(
    feature_name: str,
    license_path: str | os.PathLike[str] | None = None,
    public_key_b64: str | None = None,
) -> bool:
    info = get_license_status(license_path=license_path, public_key_b64=public_key_b64)
    return feature_name in TIER_FEATURES[info.tier]
