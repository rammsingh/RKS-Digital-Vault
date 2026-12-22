# RKS Digital Vault — User Guide

## Quick Start on Windows 11
1. Copy `.env.example` to `.env` if you want to customize paths or cloud credentials.
2. Double-click `start_vault.bat` (or run `.\start_vault.ps1` in PowerShell).
3. Your desktop browser opens automatically at `http://localhost:3000`.
4. To install on **Android / iOS**, open the printed Wi-Fi URL (`http://<LAN-IP>:3000`) on your phone and tap **Add to Home Screen** / **Install App**.

## Screens & Workflows

### 1. Dashboard (`/`)
- View indexed file count, pending duplicate groups, active quarantine count, and recoverable Google Drive space.
- Enter a folder path (e.g. `D:\Photos\2026_Archive`) and click **Start Scan**.
- Re-running a scan skips unchanged `(file_path, file_size, mtime_ns)` entries automatically.
- Toggle **Deep AI Scan (OpenCLIP ViT-B-32)** only when you need detection for heavily cropped, rotated, or color-graded photos.

### 2. Smart Duplicate Review (`/review`)
- Filter groups by `All`, `Exact`, `Compressed`, `Edited`, `Different Resolution`, or `Videos`.
- Hover any card to inspect the transparent 100-point **score breakdown**.
- **Video previews**: HTML5 `<video controls>` streams via HTTP `Range` requests for instant seeking.
- **Side-by-Side Comparison**: Press `F` (or click **Compare**) for synchronized pan & zoom between Original and Candidate.
- **Keyboard Shortcuts**: `Space` (select/deselect), `←`/`→` (navigate), `F` (compare), `Ctrl+Z` (undo).
- **Mobile Gestures**: Swipe left/right to switch groups; use the sticky bottom action bar.
- **Safe Cleanup**: Click **Approve Cleanup** to open the confirmation modal showing exact file count and MB moving to Quarantine.

### 3. File Explorer (`/files`)
- Search and filter indexed files outside duplicate groups (`RAW Only`, `Has GPS`).
- Quarantine single or bulk files. RAW files and last remaining copies require checking **Allow RAW / last-copy override**.

### 4. Quarantine Manager (`/quarantine`)
- View all `BATCH_YYYYMMDD_NNN` quarantine batches and manifest paths.
- Click **One-Click Restore Batch** at any time — **always free on every license tier**.
- **No-Overwrite Guarantee**: If an original path is occupied, the restored file is saved with a `_restored_<timestamp>` suffix so nothing is ever overwritten.

### 5. Cloud Storage Optimizer (`/cloud-optimizer`)
- Switch between **Google Drive** and **Microsoft OneDrive** source tabs.
- Choose a **Cool Drive Destination**: `Local External Drive`, `Azure Cool Tier`, or `Microsoft OneLake`.
- Run a metadata-only scan (zero downloads) to inspect `Exact Duplicates`, `Old Files`, and `Less-Used (>50 MB)`.
- Approve Offload only moves the cloud file to Trash / Recycle Bin **after** checksum verification and `manifest.json` write.

### 6. Settings & Offline License (`/settings`)
- View active tier (`FREE`, `PERSONAL_LIFETIME`, `BUSINESS_LIFETIME`) and configured `.env` paths.
- Paste an offline Ed25519 key (`RKSV1.<payload>.<signature>`) to activate instantly with no internet required.
- Export immutable `decision_audit_log` as CSV or JSON (`BUSINESS_LIFETIME`).
