"""Cool Drive offload destination interface and offloader."""

from .offloader import (
    AzureCoolTarget,
    BaseCoolDrive,
    CoolDriveOffloader,
    LocalExternalDriveTarget,
    OneLakeTarget,
    S3GlacierTarget,
)

__all__ = [
    "AzureCoolTarget",
    "BaseCoolDrive",
    "CoolDriveOffloader",
    "LocalExternalDriveTarget",
    "OneLakeTarget",
    "S3GlacierTarget",
]
