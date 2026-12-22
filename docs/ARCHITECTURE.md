# RKS Digital Vault — System Architecture

Local-first media deduplication, reversible quarantine, and multi-cloud storage optimization built for Windows 11 (designed for 3–5 TB / 10,000+ photos and videos).

## High-Level Architecture

```mermaid
flowchart LR
    PWA["Next.js PWA Frontend<br/>(Desktop + Android/iOS)"] -->|REST + HTTP Range| API["FastAPI Backend<br/>(backend/main.py)"]
    API --> DB[("SQLite WAL DB<br/>%LOCALAPPDATA%/RKS_Digital_Vault")]
    API --> ME["Media Engine<br/>(ProcessPoolExecutor)"]
    ME -->|500-row batch commits| DB
    ME --> THUMBS["WebP Thumbnail Cache<br/>(400px max width)"]
    API --> Q["Safe Quarantine Engine<br/>(manifest.json + SHA-256)"]
    API --> GD["Google Drive API v3<br/>(Metadata-Only Scan)"]
    API --> OD["Microsoft OneDrive Graph<br/>(Metadata-Only Scan)"]
    GD --> CD["Cool Drive Offloader<br/>(Local / Azure Cool / OneLake)"]
    OD --> CD
    API --> LIC["Offline Ed25519<br/>License Validator"]
```

## Non-Negotiable Safety Principles (`AGENT_RULES.md`)
1. **Zero Permanent Deletion**: Zero `os.remove()`, `os.unlink()`, or `shutil.rmtree()` calls in production code. User deletions go through the reversible Quarantine Engine.
2. **Windows 11 Long-Path Safety**: `to_long_path()` applies the `\\?\` (or `\\?\UNC\`) prefix automatically for paths exceeding 260 characters.
3. **SQLite WAL Mode**: Every connection enforces `PRAGMA journal_mode=WAL;`, `PRAGMA synchronous=NORMAL;`, `PRAGMA foreign_keys=ON;`, and `PRAGMA busy_timeout=5000;`.
4. **Single-Writer Pattern**: `ProcessPoolExecutor` workers compute hashes, thumbnails, pHashes, and EXIF in parallel and return dicts; only the main process commits to SQLite in 500-row batches.
5. **Boundary Safety Locks**:
   - All files marked `KEEP` → `0` cleanup candidates.
   - `0` files selected in cleanup/quarantine → **HTTP 400**.
   - Last remaining copy or original RAW quarantine → **HTTP 409** unless `confirm_override=true`.
   - Cloud offload moves to Google Drive Trash / OneDrive Recycle Bin **only after** MD5/SHA-256 verification and `manifest.json` write.
6. **Test-Before-Advance**: Every module ships with `pytest` unit tests passing with 0 warnings.

## Storage Layout
- **Database**: `%LOCALAPPDATA%\RKS_Digital_Vault\vault.db` (configurable via `VAULT_DATA_DIR` / `RKS_DB_PATH`).
- **Thumbnails**: `%LOCALAPPDATA%\RKS_Digital_Vault\thumbnails\<sha256[:16]>.webp`.
- **OpenCLIP Cache**: `%LOCALAPPDATA%\RKS_Digital_Vault\clip_cache.npz` (opt-in only).
- **Quarantine Vault**: `<drive_root>\.rks_vault_quarantine\BATCH_YYYYMMDD_NNN\` containing moved files and atomic `manifest.json`.
- **License Key**: `%LOCALAPPDATA%\RKS_Digital_Vault\license.key` (offline Ed25519 signature).

## Duplicate Detection & Scoring Pipelines
- **Images**: `xxHash64` + `SHA-256` exact grouping, plus 64-bit `pHash` BK-Tree (Hamming `<= 8`). Optional opt-in `OpenCLIP ViT-B-32` cosine similarity (`> 0.92`) within folder/date buckets.
- **Videos**: `FFprobe` metadata + `FFmpeg` stdout-piped keyframes (10%, 50%, 85%). Grouped on exact hash or duration `±2s` + keyframe Hamming `<= 10`.
- **100-Point Transparent Scoring**:
  - **Images**: Resolution (35) + OpenCV Laplacian Sharpness (30) + Metadata Completeness (20) + Encoding Quality (15). Zero GPS score bonus; corrupt files score `0`.
  - **Videos**: Resolution (35) + Bitrate/Codec Quality (35) + Metadata Completeness (20) + Audio/Stream Integrity (10). Corrupt streams score `0`.
