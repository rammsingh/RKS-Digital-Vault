"""Cool Drive offload destination interface and offloader."""

from .cloud_targets import AzureCoolTarget, OneLakeTarget
from .offloader import (
    BaseCoolDrive,
    CoolDriveOffloader,
    LocalExternalDriveTarget,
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
