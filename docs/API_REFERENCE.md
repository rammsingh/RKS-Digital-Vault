# RKS Digital Vault v0.3.0 — REST API Reference

Base URL (local): `http://127.0.0.1:8000`
Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

## Health
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Returns `{"status": "ok", "version": "0.2.0"}` |

## Scans
| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/scans/local` | Start scan → group → score pipeline. Body: `{root_path, max_hamming_distance=8, run_grouping=true, run_scoring=true, use_process_pool=true, use_deep_ai=false}`. |
| `GET` | `/api/scans/{job_id}/status` | Fetch scan job progress and status. |

## Duplicate Review
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/groups` | List duplicate groups. Query params: `status`, `match_type`, `media_type` (`VIDEO`), `limit`, `offset`. |
| `GET` | `/api/groups/{group_id}` | Full group details, items, thumbnail/original URLs, score breakdown, `has_gps`, `is_raw`, `media_type`. |
| `POST` | `/api/groups/{group_id}/decision` | Actions: `KEEP_SELECTED`, `KEEP_BEST`, `KEEP_ALL`, `SKIP`, `REJECT_AI` with optional `keep_file_ids` and `reason`. |
| `POST` | `/api/groups/{group_id}/approve-cleanup` | Enforces boundary locks: `HTTP 400` on 0 selected, `HTTP 409` on last-copy or RAW without `confirm_override=true`. |

## File Explorer
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/files` | Search/filter indexed files (`q`, `source_type`, `is_raw`, `is_corrupt`, `has_gps`, `limit`, `offset`). |
| `POST` | `/api/files/quarantine` | Single/bulk quarantine. `HTTP 400` on empty selection, `HTTP 409` on RAW or last-copy without override. |

## Quarantine & Audit
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/quarantine/batches` | List quarantine batches with item/moved/restored/locked counts. |
| `POST` | `/api/quarantine/{batch_id}/restore` | Restore batch with strict no-overwrite protection (**always free**). |
| `POST` | `/api/audit/undo-last` | Undo the most recent group decision or quarantine batch creation. |
| `GET` | `/api/audit/export` | Export `decision_audit_log` (`?format=csv` or `json`). Requires `BUSINESS_LIFETIME` (`HTTP 402` otherwise). |

## Cloud Optimizers (Google Drive & OneDrive)
| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/{gdrive\|onedrive}/connect` | Connect provider via OAuth2 / MSAL and configure Cool Drive destination. |
| `POST` | `/api/{gdrive\|onedrive}/scan` | Metadata-only cloud scan (zero file downloads). |
| `GET` | `/api/{gdrive\|onedrive}/report` | Optimization summary with recoverable GB (`old_months`, `cold_months`). |
| `POST` | `/api/{gdrive\|onedrive}/offload/approve` | Requires `user_confirmed=true` (`HTTP 400` otherwise). Verifies MD5/SHA-256 before moving cloud item to Trash/Recycle Bin (`HTTP 409` on mismatch). |
| `POST` | `/api/{gdrive\|onedrive}/offload/{offload_id}/restore` | One-click restore back to Google Drive / OneDrive. |

## Licensing
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/license/status` | Active tier (`FREE`, `PERSONAL_LIFETIME`, `BUSINESS_LIFETIME`), customer info, and `.env` paths. |
| `POST` | `/api/license/activate` | Verify and save offline Ed25519 key (`RKSV1.<payload>.<sig>`). |
| `POST` | `/api/license/deactivate` | Deactivate key and revert cleanly to `FREE`. |

## Media Serving
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/media/thumb/{file_id}` | Serves cached `400px` WebP thumbnail. |
| `GET` | `/api/media/original/{file_id}` | Streams full-res image or video with HTTP `Range` (`206 Partial Content`) support for instant seeking. |
