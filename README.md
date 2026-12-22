# RKS Digital Vault v0.3.0

Local-first photo & video deduplication, safe reversible quarantine, multi-cloud storage optimizer, and offline-licensed desktop/mobile PWA built for Windows 11.

## Non-Negotiable Safety Rules
See [AGENT_RULES.md](AGENT_RULES.md):
- Zero `os.remove()`, `os.unlink()`, or `shutil.rmtree()` anywhere in the codebase.
- Windows 11 long-path safety (`\\?\` prefix for paths > 260 chars).
- SQLite in WAL mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`).
- Single-writer pattern (`ProcessPoolExecutor` workers return results; main process commits in 500-row batches).
- Boundary safety rules enforced in the API layer (HTTP 400 on empty selection, HTTP 409 on last-copy or RAW quarantine without override).
- `pytest` unit tests for every module with zero warnings.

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

## v0.3.0 Feature Matrix & Licensing Tiers

| Feature | FREE | PERSONAL_LIFETIME | BUSINESS_LIFETIME |
| :--- | :---: | :---: | :---: |
| Local Scan | Up to 5,000 files | Unlimited | Unlimited |
| Local Quarantine & Restore | Always FREE | Included | Included |
| Basic Duplicate Review | Included | Included | Included |
| Video Duplicates (`FFmpeg`/`FFprobe`) | — | Included | Included |
| OpenCLIP Deep AI Scan (opt-in) | — | Included | Included |
| Google Drive & OneDrive Optimizer | — | Included | Included |
| Local External Cool Drive | — | Included | Included |
| Azure Cool / Archive Tier Target | — | — | Included |
| Microsoft Fabric OneLake Target | — | — | Included |
| Priority Audit Log Export (CSV/JSON) | — | — | Included |

Licenses use **100% offline Ed25519 signature verification** (zero phone-home calls). Users can **always** restore quarantined files even on the `FREE` tier.

## Configuration
Copy [.env.example](.env.example) to `.env` to configure:
- `VAULT_DATA_DIR`, `DEFAULT_QUARANTINE_DIR`, `COOL_DRIVE_PATH`
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- `MS_CLIENT_ID`, `MS_TENANT_ID`, `MS_CLIENT_SECRET`
- `AZURE_STORAGE_CONNECTION_STRING`
- `ONELAKE_WORKSPACE_ID`, `ONELAKE_LAKEHOUSE_ID`

## Pilot Dataset & Testing
```powershell
python scripts/create_pilot_dataset.py .\pilot_dataset
python -m pytest -v
```
Follow [docs/PILOT_TEST_CHECKLIST.md](docs/PILOT_TEST_CHECKLIST.md) for manual end-to-end verification.

## Admin License Generation (Internal Only)
```powershell
python scripts/generate_license.py keygen --out-dir .\license_keys
python scripts/generate_license.py sign --private-key .\license_keys\private.b64 `
    --name "Customer Name" --email "customer@example.com" --tier BUSINESS_LIFETIME
```
Never commit private keys or `.env` files.
