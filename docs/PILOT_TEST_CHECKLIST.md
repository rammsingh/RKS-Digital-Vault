# Pilot Test Checklist — RKS Digital Vault v0.2

Run through this end-to-end checklist against the 200-file synthetic pilot dataset before scanning any real photo library.

## 1. Setup
- [ ] Generate pilot dataset:
  ```powershell
  python scripts/create_pilot_dataset.py .\pilot_dataset
  ```
- [ ] Confirm exactly **200 files** were created (exact duplicates, compressed, resized, blurry, RAW+JPG pairs, 1 corrupt file, unique files).
- [ ] Start backend (`uvicorn backend.main:app --reload`) and verify `GET http://127.0.0.1:8000/api/health` returns `{"status": "ok"}`.
- [ ] Start frontend (`npm --prefix frontend run dev`) and open `http://localhost:3000`.

## 2. Scan & Resume Verification
- [ ] Launch a Local Scan on `.\pilot_dataset` from the Dashboard.
- [ ] Verify scan completes with `200` total files and `1` corrupt file flagged (`corrupt_test.jpg`).
- [ ] Verify WebP thumbnails are stored in `%LOCALAPPDATA%\RKS_Digital_Vault\thumbnails\` and **no** thumbnails exist inside `.\pilot_dataset`.
- [ ] Re-run the scan on `.\pilot_dataset` and verify `processed_files == 0` and `skipped_files == 200` (resume capability).

## 3. Duplicate Review & Safety Locks
- [ ] Open `/review` and filter by `Exact`, `Compressed`, `Edited`, and `Different Resolution`.
- [ ] Hover over a card to verify the 100-point score breakdown tooltip (Resolution 35, Sharpness 30, Metadata 20, Encoding 15; GPS bonus = 0).
- [ ] Verify `corrupt_test.jpg` is never recommended as Best Candidate.
- [ ] Press `F` (or click Compare) to verify synchronized pan & zoom in the Side-by-Side Comparison Modal.
- [ ] Test keyboard shortcuts: `Space` (select), `←`/`→` (navigate), `Ctrl+Z` (undo).
- [ ] Click `Keep All` and verify 0 cleanup candidates.
- [ ] Click `Keep Best Candidate` → `Approve Cleanup` → verify confirmation modal shows exact file count and MB.

## 4. Quarantine & Restore Verification
- [ ] Confirm cleanup creates `BATCH_YYYYMMDD_NNN` under `<drive_root>\.rks_vault_quarantine\` with a valid `manifest.json`.
- [ ] Open `/quarantine`, verify batch counts, and click **One-Click Restore Batch**.
- [ ] Confirm original files return intact with matching SHA-256 checksums.
- [ ] Test no-overwrite restore: place a dummy file at an original path, restore, and confirm `_restored_<timestamp>` is created without overwriting.

## 5. File Explorer & Override Safeguards
- [ ] Open `/files`, filter by `RAW Only`, and verify `IMG_PAIR_*.CR2` files appear.
- [ ] Attempt to quarantine a RAW file **without** checking override → confirm HTTP 409 warning blocks it.
- [ ] Check override and confirm quarantine succeeds and appears in `/quarantine`.

## 6. Mobile PWA Verification
- [ ] Open the app on Android Chrome or iOS Safari on the same local network.
- [ ] Verify "Add to Home Screen" / Install App prompt appears (`manifest.json` + service worker active).
- [ ] Verify swipe left/right navigates groups in `/review` and the sticky bottom action bar remains accessible.
