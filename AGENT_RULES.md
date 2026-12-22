# AGENT_RULES.md — RKS Digital Vault v0.2

Non-negotiable engineering rules for **RKS Digital Vault v0.2** (Local-First Web Architecture for Windows 11). These rules MUST be followed in every module and subsequent step.

1. **Zero Permanent File Deletion**: ZERO `os.remove()` or permanent file deletion anywhere in the codebase. All deletions must go through the reversible Quarantine Engine.
2. **Windows 11 Long-Path Safety**: Handle paths longer than 260 characters using the `\\?\` prefix where needed.
3. **SQLite WAL Mode**: SQLite must run in WAL mode:
   ```sql
   PRAGMA journal_mode=WAL;
   PRAGMA synchronous=NORMAL;
   ```
4. **Single-Writer Pattern**: `ProcessPoolExecutor` workers only compute hashes, thumbnails, and EXIF metadata and return results; the main process commits to SQLite in 500-row batches.
5. **Boundary Safety Rules**:
   - If all files in a duplicate group are selected to Keep → 0 cleanup candidates.
   - If 0 files are selected in a group cleanup → block approval (HTTP 400).
   - Last remaining copy quarantine → require explicit override flag.
   - Original RAW file quarantine → require strong preservation confirmation flag.
6. **Test-Before-Advance**: Every module must include `pytest` unit tests before moving to the next module.
