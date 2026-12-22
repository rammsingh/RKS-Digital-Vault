# RKS Digital Vault v0.2

Local-first photo deduplication, safe reversible quarantine, and cloud storage optimizer built for Windows 11 with a mobile-ready Progressive Web App (PWA).

## Non-Negotiable Safety Rules
See [AGENT_RULES.md](AGENT_RULES.md):
- Zero `os.remove()` / permanent deletion anywhere in the codebase.
- Windows 11 long-path safety (`\\?\` prefix for paths > 260 chars).
- SQLite in WAL mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`).
- Single-writer pattern (`ProcessPoolExecutor` workers return results; main process commits in 500-row batches).
- Boundary safety rules enforced in the API layer (HTTP 400 on empty selection, HTTP 409 on last-copy or RAW quarantine without override).
- `pytest` unit tests for every module.

## Windows 11 One-Click Launch
Double-click `start_vault.bat` or run:
```powershell
.\start_vault.ps1
```
The launcher activates `.venv` (if present), starts FastAPI (`0.0.0.0:8000`) and the Next.js PWA (`0.0.0.0:3000`), prints your local Wi-Fi URL (`http://<LAN-IP>:3000`) for mobile installation, and opens `http://localhost:3000`.

### Manual Startup (Development)
```powershell
# Backend
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Frontend
cd frontend
npm run dev   # or npm.cmd run dev if PowerShell restricts npm.ps1
```
API docs: `http://127.0.0.1:8000/docs`

## Configuration
Copy [.env.example](.env.example) to `.env` to customize `VAULT_DATA_DIR`, `DEFAULT_QUARANTINE_DIR`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `COOL_DRIVE_PATH`.

## Pilot Dataset & Testing
```powershell
# Generate 200-file synthetic pilot dataset
python scripts/create_pilot_dataset.py .\pilot_dataset

# Run full test suite (database, media engine, scorer, quarantine, gdrive, API, E2E pilot)
python -m pytest -v
```
Follow [docs/PILOT_TEST_CHECKLIST.md](docs/PILOT_TEST_CHECKLIST.md) for manual end-to-end verification.

## v0.2.0 Release Summary
- **SQLite WAL Layer (`database/`)**: 8 relational tables with foreign keys, indexes, `%LOCALAPPDATA%/RKS_Digital_Vault/` default storage, Windows long-path helper, and 500-row batch commits.
- **Media Engine (`media-engine/`)**: Resume-capable `ProcessPoolExecutor` scanner (`xxHash64`, `SHA-256`, `pHash`/`dHash`, 400px WebP thumbnails, EXIF/GPS extraction, corrupt-file handling, RAW+JPEG pairing), BK-Tree duplicate grouper, and transparent 100-point Best Candidate scorer (zero GPS score bonus, corrupt files score 0).
- **Safe Quarantine (`quarantine/`)**: Same-volume atomic moves, cross-drive SHA-256-verified moves, `FAILED_LOCKED` resilience, `manifest.json` recovery, strict no-overwrite restores, and full audit logging.
- **Cloud Optimizer (`connectors/`)**: Google Drive API v3 metadata-only scanner and pluggable Cool Drive offloader (`LocalExternalDriveTarget` + S3 Glacier / Azure Cool / OneLake stubs) with checksum verification before moving Drive files to Trash.
- **FastAPI REST Backend (`backend/`)**: Full API with boundary safety locks (HTTP 400 / 409) and LAN CORS for mobile PWA clients.
- **Next.js PWA Frontend (`frontend/`)**: Dashboard, virtualized Smart Duplicate Review with synchronized pan/zoom comparison modal, File Explorer, Quarantine Manager, Google Drive Optimizer, swipe/touch optimizations, service worker, and installable manifest.
