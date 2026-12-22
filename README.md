# RKS Digital Vault v0.2

Local-first photo deduplication, safe reversible quarantine, and cloud storage optimizer built for Windows 11.

## Non-Negotiable Safety Rules
See [AGENT_RULES.md](AGENT_RULES.md):
- Zero `os.remove()` / permanent deletion anywhere in the codebase.
- Windows 11 long-path safety (`\\?\` prefix for paths > 260 chars).
- SQLite in WAL mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`).
- Single-writer pattern (`ProcessPoolExecutor` workers return results; main process commits in 500-row batches).
- Boundary safety rules enforced in the API layer (HTTP 400 on empty selection, HTTP 409 on last-copy or RAW quarantine without override).
- `pytest` unit tests for every module.

## Architecture
- `database/` — SQLite WAL schema (`schema.sql`) and batch writer (`db.py`), stored by default in `%LOCALAPPDATA%/RKS_Digital_Vault/`.
- `media-engine/` — Parallel scanner (`scanner.py`), BK-Tree perceptual duplicate grouper (`grouper.py`), and 100-point Best Candidate scorer (`scorer.py`).
- `quarantine/` — Atomic same-volume & SHA-256-verified cross-drive quarantine engine (`manager.py`) with `manifest.json` recovery.
- `connectors/` — Google Drive API v3 metadata optimizer (`google_drive/client.py`) and pluggable Cool Drive offloader (`cool_drive/offloader.py`).
- `backend/` — FastAPI REST API (`main.py` + `routers/`).
- `frontend/` — Next.js (App Router) + TypeScript + Tailwind CSS PWA.

## Windows 11 Startup Commands

### 1. Start the FastAPI Backend
```powershell
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```
API docs: `http://127.0.0.1:8000/docs`

### 2. Start the Next.js Frontend (PWA)
```powershell
cd frontend
npm run dev
```
*(If PowerShell blocks `npm.ps1`, use `npm.cmd run dev` instead.)*

Open `http://localhost:3000`.

### 3. Generate the 200-File Synthetic Pilot Dataset
```powershell
python scripts/create_pilot_dataset.py .\pilot_dataset
```
Then follow [docs/PILOT_TEST_CHECKLIST.md](docs/PILOT_TEST_CHECKLIST.md).

### 4. Run Automated Tests
```powershell
python -m pytest -v
```
