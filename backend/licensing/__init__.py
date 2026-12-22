"""Offline Ed25519 lifetime licensing for RKS Digital Vault."""

from .validator import (
    DEFAULT_PUBLIC_KEY_B64,
    TIER_FEATURES,
    LicenseInfo,
    LicenseTier,
    LicenseValidationError,
    activate_license,
    deactivate_license,
    get_license_path,
    get_license_status,
    has_feature,
    verify_license_key,
)

__all__ = [
    "DEFAULT_PUBLIC_KEY_B64",
    "TIER_FEATURES",
    "LicenseInfo",
    "LicenseTier",
    "LicenseValidationError",
    "activate_license",
    "deactivate_license",
    "get_license_path",
    "get_license_status",
    "has_feature",
    "verify_license_key",
]
