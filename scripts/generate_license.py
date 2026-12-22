"""Admin-only CLI utility for RKS Global AI Consulting Pvt. Ltd. internal use.

Generates Ed25519 keypairs and signs offline customer license keys for
RKS Digital Vault. NEVER imported by the application runtime.

Usage:
    python scripts/generate_license.py keygen --out-dir ./keys
    python scripts/generate_license.py sign --private-key ./keys/private.b64 \
        --name "Jane Doe" --email "jane@example.com" --tier PERSONAL_LIFETIME
"""

from __future__ import annotations

import argparse
import base64
import json
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

LICENSE_PREFIX = "RKSV1"
VALID_TIERS = ("FREE", "PERSONAL_LIFETIME", "BUSINESS_LIFETIME")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_keypair() -> tuple[str, str]:
    """Return ``(private_key_b64, public_key_b64)`` raw 32-byte Ed25519 keys."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_bytes = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_bytes = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(priv_bytes).decode("ascii"), base64.b64encode(pub_bytes).decode("ascii")


def sign_license(
    private_key_b64: str,
    customer_name: str,
    email: str,
    tier: str,
    issued_at: str | None = None,
) -> str:
    if tier not in VALID_TIERS:
        raise ValueError(f"Invalid tier {tier!r}. Choose from {VALID_TIERS}.")
    priv = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    payload = {
        "customer_name": customer_name,
        "email": email,
        "tier": tier,
        "issued_at": issued_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig_bytes = priv.sign(payload_bytes)
    return f"{LICENSE_PREFIX}.{_b64url_encode(payload_bytes)}.{_b64url_encode(sig_bytes)}"


def main() -> None:
    parser = argparse.ArgumentParser(description="RKS Digital Vault offline license generator (admin only)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_kg = sub.add_parser("keygen", help="Generate a new Ed25519 keypair")
    p_kg.add_argument("--out-dir", type=Path, default=Path("license_keys"))

    p_sign = sub.add_parser("sign", help="Sign a customer license key")
    p_sign.add_argument("--private-key", type=Path, required=True)
    p_sign.add_argument("--name", required=True)
    p_sign.add_argument("--email", required=True)
    p_sign.add_argument("--tier", choices=VALID_TIERS, required=True)

    args = parser.parse_args()
    if args.command == "keygen":
        priv_b64, pub_b64 = generate_keypair()
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "private.b64").write_text(priv_b64, encoding="utf-8")
        (args.out_dir / "public.b64").write_text(pub_b64, encoding="utf-8")
        print(f"Keypair saved to {args.out_dir.resolve()}")
        print(f"Public Key (set as RKS_LICENSE_PUBLIC_KEY): {pub_b64}")
    elif args.command == "sign":
        priv_b64 = args.private_key.read_text(encoding="utf-8").strip()
        key = sign_license(priv_b64, args.name, args.email, args.tier)
        print(key)


if __name__ == "__main__":
    main()
