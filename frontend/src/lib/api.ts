export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") || "http://127.0.0.1:8000";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      // keep default message
    }
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

export interface ScoreBreakdown {
  is_corrupt?: boolean;
  resolution?: { score: number; max: number; megapixels?: number; dimensions?: string };
  sharpness?: { score: number; max: number; laplacian_var?: number };
  metadata?: { score: number; max: number; notes?: string[] };
  encoding?: { score: number; max: number; bytes_per_pixel?: number; note?: string };
  privacy?: { has_gps: boolean; gps_score_bonus: number };
  summary?: string;
}

export interface GroupSummary {
  group_id: string;
  status: "PENDING_REVIEW" | "APPROVED" | "SKIPPED" | "FALSE_POSITIVE";
  match_type: "EXACT" | "COMPRESSED" | "EDITED" | "DIFF_RES";
  ai_best_file_id: string | null;
  reviewed_at: string | null;
  item_count: number;
  cleanup_pending_count: number;
}

export interface GroupItem {
  file_id: string;
  file_path: string;
  source_type: string;
  file_size: number;
  width: number | null;
  height: number | null;
  format: string | null;
  media_type?: "IMAGE" | "VIDEO";
  is_raw: boolean;
  is_corrupt: boolean;
  has_gps: boolean;
  exif: Record<string, unknown> | null;
  thumbnail_url: string;
  original_url: string;
  user_decision: "UNDECIDED" | "KEEP" | "CLEANUP_PENDING" | "QUARANTINED";
  total_score: number;
  score_breakdown: ScoreBreakdown | null;
}

export interface GroupDetail {
  group_id: string;
  status: string;
  match_type: "EXACT" | "COMPRESSED" | "EDITED" | "DIFF_RES";
  ai_best_file_id: string | null;
  reviewed_at: string | null;
  items: GroupItem[];
}

export interface FileRecord {
  file_id: string;
  file_path: string | null;
  source_type: string;
  file_size: number;
  width: number | null;
  height: number | null;
  format: string | null;
  media_type?: "IMAGE" | "VIDEO";
  is_raw: boolean;
  is_corrupt: boolean;
  has_gps: boolean;
  exif: Record<string, unknown> | null;
  thumbnail_url: string;
  original_url: string;
  created_at: string;
}

export interface QuarantineBatch {
  batch_id: string;
  manifest_path: string;
  status: "QUARANTINED" | "RESTORED" | "PURGED";
  retention_until: string | null;
  created_at: string;
  item_count: number;
  moved_count: number;
  restored_count: number;
  failed_locked_count: number;
}

export interface GDriveCandidate {
  id: string;
  name: string;
  size?: string | number;
  size_bytes?: number;
  md5Checksum?: string;
  modifiedTime?: string;
  viewedByMeTime?: string;
  mimeType?: string;
  category?: string;
}

export interface GDriveReport {
  total_scanned_files: number;
  old_months_threshold: number;
  cold_months_threshold: number;
  total_unique_recoverable_bytes: number;
  total_unique_recoverable_gb: number;
  categories: {
    exact_duplicates: { count: number; bytes: number; gb: number };
    old_files: { count: number; bytes: number; gb: number };
    cold_files: { count: number; bytes: number; gb: number };
  };
  candidates: {
    exact_duplicates: GDriveCandidate[];
    old_files: GDriveCandidate[];
    cold_files: GDriveCandidate[];
  };
}

export const mediaUrl = (relativePath: string) =>
  relativePath.startsWith("http") ? relativePath : `${API_BASE}${relativePath}`;

export const vaultApi = {
  health: () => apiFetch<{ status: string; version: string }>("/api/health"),

  startLocalScan: (root_path: string, max_hamming_distance = 8, use_deep_ai = false) =>
    apiFetch<{
      job_id: string;
      total_files: number;
      processed_files: number;
      skipped_files: number;
      corrupt_files: number;
      grouping?: { groups_created: number };
      deep_ai?: { clip_groups_created?: number; skipped?: boolean; reason?: string } | null;
    }>("/api/scans/local", {
      method: "POST",
      body: JSON.stringify({ root_path, max_hamming_distance, use_deep_ai }),
    }),

  getScanStatus: (jobId: string) =>
    apiFetch<{
      job_id: string;
      status: string;
      total_files: number;
      processed_files: number;
    }>(`/api/scans/${encodeURIComponent(jobId)}/status`),

  listGroups: (params?: { status?: string; match_type?: string; media_type?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.match_type) qs.set("match_type", params.match_type);
    if (params?.media_type) qs.set("media_type", params.media_type);
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.offset) qs.set("offset", String(params.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<{ total: number; items: GroupSummary[] }>(`/api/groups${suffix}`);
  },

  getGroup: (groupId: string) =>
    apiFetch<GroupDetail>(`/api/groups/${encodeURIComponent(groupId)}`),

  setGroupDecision: (
    groupId: string,
    body: {
      action: "KEEP_SELECTED" | "KEEP_BEST" | "KEEP_ALL" | "SKIP" | "REJECT_AI";
      keep_file_ids?: string[];
      reason?: string;
    }
  ) =>
    apiFetch<{
      group_id: string;
      status: string;
      cleanup_candidate_count: number;
      cleanup_candidate_ids: string[];
    }>(`/api/groups/${encodeURIComponent(groupId)}/decision`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  approveGroupCleanup: (
    groupId: string,
    body: { file_ids?: string[]; confirm_override?: boolean; confirm_raw_preservation?: boolean }
  ) =>
    apiFetch<{
      group_id: string;
      status: string;
      cleanup_candidate_count: number;
      quarantined_count: number;
      batch_id?: string;
      message?: string;
    }>(`/api/groups/${encodeURIComponent(groupId)}/approve-cleanup`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listFiles: (params?: { q?: string; is_raw?: boolean; has_gps?: boolean; is_corrupt?: boolean; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.is_raw !== undefined) qs.set("is_raw", String(params.is_raw));
    if (params?.has_gps !== undefined) qs.set("has_gps", String(params.has_gps));
    if (params?.is_corrupt !== undefined) qs.set("is_corrupt", String(params.is_corrupt));
    qs.set("limit", String(params?.limit ?? 100));
    return apiFetch<{ total: number; items: FileRecord[] }>(`/api/files?${qs.toString()}`);
  },

  quarantineFiles: (body: {
    file_ids: string[];
    confirm_override?: boolean;
    confirm_raw_preservation?: boolean;
  }) =>
    apiFetch<{ batch_id: string; moved_count: number; failed_locked_count: number }>(
      "/api/files/quarantine",
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),

  listQuarantineBatches: () =>
    apiFetch<{ items: QuarantineBatch[] }>("/api/quarantine/batches"),

  restoreBatch: (batchId: string) =>
    apiFetch<{ batch_id: string; restored_count: number; status: string }>(
      `/api/quarantine/${encodeURIComponent(batchId)}/restore`,
      { method: "POST" }
    ),

  undoLast: () =>
    apiFetch<{ undone_action: string; entity_id: string }>("/api/audit/undo-last", {
      method: "POST",
    }),

  connectGDrive: (body: {
    client_secrets_path?: string;
    token_path?: string;
    cool_drive_root?: string;
  }) =>
    apiFetch<{ connected: boolean; cool_drive_root: string | null }>("/api/gdrive/connect", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  scanGDrive: () =>
    apiFetch<{ scanned_count: number }>("/api/gdrive/scan", { method: "POST" }),

  getGDriveReport: (oldMonths = 12, coldMonths = 12) =>
    apiFetch<GDriveReport>(`/api/gdrive/report?old_months=${oldMonths}&cold_months=${coldMonths}`),

  approveGDriveOffload: (body: {
    file_meta: Record<string, unknown>;
    user_confirmed: boolean;
    cool_drive_root?: string;
  }) =>
    apiFetch<{ offload_id: string; status: string; cool_drive_path: string }>(
      "/api/gdrive/offload/approve",
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),

  restoreGDriveOffload: (offloadId: string) =>
    apiFetch<{ offload_id: string; status: string }>(
      `/api/gdrive/offload/${encodeURIComponent(offloadId)}/restore`,
      { method: "POST" }
    ),

  connectOneDrive: (body: {
    client_id?: string;
    tenant_id?: string;
    cool_drive_root?: string;
    destination_type?: "local" | "azure_cool" | "onelake";
  }) =>
    apiFetch<{ connected: boolean; destination_type: string; cool_drive_root: string | null }>(
      "/api/onedrive/connect",
      { method: "POST", body: JSON.stringify(body) }
    ),

  scanOneDrive: () =>
    apiFetch<{ scanned_count: number }>("/api/onedrive/scan", { method: "POST" }),

  getOneDriveReport: (oldMonths = 12, coldMonths = 12) =>
    apiFetch<GDriveReport>(`/api/onedrive/report?old_months=${oldMonths}&cold_months=${coldMonths}`),

  approveOneDriveOffload: (body: {
    file_meta: Record<string, unknown>;
    user_confirmed: boolean;
    destination_type?: "local" | "azure_cool" | "onelake";
    cool_drive_root?: string;
  }) =>
    apiFetch<{ offload_id: string; status: string; cool_drive_path: string }>(
      "/api/onedrive/offload/approve",
      { method: "POST", body: JSON.stringify(body) }
    ),

  getLicenseStatus: () =>
    apiFetch<{
      tier: "FREE" | "PERSONAL_LIFETIME" | "BUSINESS_LIFETIME";
      customer_name: string | null;
      email: string | null;
      issued_at: string | null;
      valid: boolean;
      features: string[];
      max_local_files: number | null;
      config: {
        vault_data_dir: string;
        default_quarantine_dir: string;
        cool_drive_path: string;
      };
    }>("/api/license/status"),

  activateLicense: (license_key: string) =>
    apiFetch<{ tier: string; customer_name: string | null; valid: boolean }>(
      "/api/license/activate",
      { method: "POST", body: JSON.stringify({ license_key }) }
    ),

  deactivateLicense: () =>
    apiFetch<{ deactivated: boolean; tier: string }>("/api/license/deactivate", {
      method: "POST",
    }),
};
