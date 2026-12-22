"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckSquare, MapPin, Search, ShieldAlert, Square, Trash2 } from "lucide-react";
import { ApiError, FileRecord, mediaUrl, vaultApi } from "@/lib/api";
import { basename, formatBytes } from "@/lib/format";

export default function FileExplorerPage() {
  const [query, setQuery] = useState("");
  const [onlyRaw, setOnlyRaw] = useState(false);
  const [onlyGps, setOnlyGps] = useState(false);
  const [files, setFiles] = useState<FileRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [confirmOverride, setConfirmOverride] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadFiles = useCallback(async () => {
    setError(null);
    try {
      const res = await vaultApi.listFiles({
        q: query.trim() || undefined,
        is_raw: onlyRaw ? true : undefined,
        has_gps: onlyGps ? true : undefined,
        limit: 120,
      });
      setFiles(res.items);
      setTotal(res.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load files.");
    }
  }, [query, onlyRaw, onlyGps]);

  useEffect(() => {
    loadFiles();
  }, [loadFiles]);

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleQuarantine = async (ids: string[]) => {
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.quarantineFiles({
        file_ids: ids,
        confirm_override: confirmOverride,
      });
      setMessage(`Moved ${res.moved_count} file(s) to Quarantine batch ${res.batch_id}.`);
      setSelectedIds(new Set());
      setConfirmOverride(false);
      await loadFiles();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setError(`${e.message} Enable "Allow RAW / last-copy override" to proceed.`);
      } else {
        setError(e instanceof Error ? e.message : "Quarantine failed.");
      }
    }
  };

  return (
    <div className="max-w-7xl mx-auto space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">File Explorer</h1>
          <p className="text-xs text-slate-400">
            Browse and search {total.toLocaleString()} indexed files outside duplicate groups.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={confirmOverride}
              onChange={(e) => setConfirmOverride(e.target.checked)}
            />
            <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
            Allow RAW / last-copy override
          </label>
          <button
            disabled={selectedIds.size === 0}
            onClick={() => handleQuarantine(Array.from(selectedIds))}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-vault-danger text-white text-xs font-semibold hover:bg-red-500 disabled:opacity-40"
          >
            <Trash2 className="w-3.5 h-3.5" />
            Move Selected to Quarantine ({selectedIds.size})
          </button>
        </div>
      </div>

      {/* Search & Filters */}
      <div className="flex flex-col sm:flex-row gap-2">
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by file path or name..."
            className="w-full pl-9 pr-3 py-2 rounded-lg bg-vault-surface border border-vault-border text-sm focus:outline-none focus:border-vault-accent"
          />
        </div>
        <button
          onClick={() => setOnlyRaw((v) => !v)}
          className={`px-3 py-2 rounded-lg text-xs border ${
            onlyRaw
              ? "bg-purple-500/20 border-purple-400 text-purple-200"
              : "bg-vault-surface border-vault-border text-slate-300"
          }`}
        >
          RAW Only
        </button>
        <button
          onClick={() => setOnlyGps((v) => !v)}
          className={`px-3 py-2 rounded-lg text-xs border ${
            onlyGps
              ? "bg-sky-500/20 border-sky-400 text-sky-200"
              : "bg-vault-surface border-vault-border text-slate-300"
          }`}
        >
          Has GPS
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-200 text-sm">
          {error}
        </div>
      )}
      {message && (
        <div className="p-3 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-emerald-200 text-sm">
          {message}
        </div>
      )}

      {/* Responsive File Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {files.map((f) => {
          const checked = selectedIds.has(f.file_id);
          return (
            <div
              key={f.file_id}
              className={`rounded-xl bg-vault-surface border p-2.5 space-y-2 ${
                checked ? "border-vault-accent" : "border-vault-border"
              }`}
            >
              <div
                onClick={() => toggleSelect(f.file_id)}
                className="relative aspect-video rounded-lg bg-black/50 overflow-hidden cursor-pointer flex items-center justify-center"
              >
                <img
                  src={mediaUrl(f.thumbnail_url)}
                  alt={basename(f.file_path)}
                  className="w-full h-full object-contain"
                  loading="lazy"
                />
                <div className="absolute top-1.5 left-1.5">
                  {checked ? (
                    <CheckSquare className="w-4 h-4 text-vault-accent bg-black/60 rounded" />
                  ) : (
                    <Square className="w-4 h-4 text-slate-300 bg-black/60 rounded" />
                  )}
                </div>
                <div className="absolute top-1.5 right-1.5 flex gap-1">
                  {f.is_raw && (
                    <span className="px-1.5 py-0.5 rounded bg-purple-600 text-[10px] font-semibold">
                      RAW
                    </span>
                  )}
                  {f.has_gps && (
                    <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-sky-600 text-[10px]">
                      <MapPin className="w-2.5 h-2.5" />
                    </span>
                  )}
                </div>
              </div>
              <div className="space-y-0.5">
                <div className="text-xs font-medium truncate">{basename(f.file_path)}</div>
                <div className="text-[11px] text-slate-400">
                  {formatBytes(f.file_size)} · {f.format || "?"}
                </div>
              </div>
              <button
                onClick={() => handleQuarantine([f.file_id])}
                className="w-full py-1.5 rounded-lg bg-vault-card hover:bg-red-500/20 text-xs text-slate-200 hover:text-red-200 border border-vault-border transition"
              >
                Move to Quarantine
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
