"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  AlertTriangle,
  Award,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  MapPin,
  Maximize2,
  ShieldAlert,
  Square,
  Trash2,
  Undo2,
} from "lucide-react";
import {
  ApiError,
  GroupDetail,
  GroupItem,
  GroupSummary,
  mediaUrl,
  vaultApi,
} from "@/lib/api";
import { basename, formatBytes, formatMB } from "@/lib/format";
import { CompareModal } from "@/components/CompareModal";

const MATCH_FILTERS = [
  { key: "", label: "All", mediaType: "" },
  { key: "EXACT", label: "Exact", mediaType: "" },
  { key: "COMPRESSED", label: "Compressed", mediaType: "" },
  { key: "EDITED", label: "Edited", mediaType: "" },
  { key: "DIFF_RES", label: "Different Resolution", mediaType: "" },
  { key: "VIDEOS", label: "Videos", mediaType: "VIDEO" },
];

export default function ReviewPage() {
  const [matchFilter, setMatchFilter] = useState("");
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [groupIdx, setGroupIdx] = useState(0);
  const [detail, setDetail] = useState<GroupDetail | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [focusedIdx, setFocusedIdx] = useState(0);
  const [compareOpen, setCompareOpen] = useState(false);
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [confirmOverride, setConfirmOverride] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const listParentRef = useRef<HTMLDivElement>(null);
  const swipeStartXRef = useRef<number | null>(null);

  const handleTouchStart = (e: React.TouchEvent) => {
    swipeStartXRef.current = e.touches[0]?.clientX ?? null;
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (swipeStartXRef.current === null) return;
    const endX = e.changedTouches[0]?.clientX ?? swipeStartXRef.current;
    const dx = endX - swipeStartXRef.current;
    swipeStartXRef.current = null;
    if (Math.abs(dx) < 60) return;
    if (dx < 0) {
      setGroupIdx((i) => Math.min(Math.max(0, groups.length - 1), i + 1));
    } else {
      setGroupIdx((i) => Math.max(0, i - 1));
    }
  };

  const loadGroups = useCallback(async () => {
    setError(null);
    try {
      const res = await vaultApi.listGroups({
        match_type: matchFilter && matchFilter !== "VIDEOS" ? matchFilter : undefined,
        media_type: matchFilter === "VIDEOS" ? "VIDEO" : undefined,
        limit: 500,
      });
      setGroups(res.items);
      setGroupIdx((prev) => (res.items.length === 0 ? 0 : Math.min(prev, res.items.length - 1)));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load duplicate groups.");
    }
  }, [matchFilter]);

  useEffect(() => {
    loadGroups();
  }, [loadGroups]);

  const currentSummary = groups[groupIdx] ?? null;

  const loadDetail = useCallback(async (groupId: string) => {
    try {
      const d = await vaultApi.getGroup(groupId);
      setDetail(d);
      setFocusedIdx(0);
      const initialKeep = d.items
        .filter((i) => i.user_decision === "KEEP")
        .map((i) => i.file_id);
      if (initialKeep.length > 0) {
        setSelectedIds(new Set(initialKeep));
      } else if (d.ai_best_file_id) {
        setSelectedIds(new Set([d.ai_best_file_id]));
      } else {
        setSelectedIds(new Set());
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load group details.");
    }
  }, []);

  useEffect(() => {
    if (currentSummary) {
      loadDetail(currentSummary.group_id);
    } else {
      setDetail(null);
    }
  }, [currentSummary, loadDetail]);

  const items = detail?.items ?? [];

  const rowVirtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => listParentRef.current,
    estimateSize: () => 290,
    overscan: 4,
  });

  const cleanupCandidates = useMemo(() => {
    if (!detail) return [];
    const pending = detail.items.filter((i) => i.user_decision === "CLEANUP_PENDING");
    if (pending.length > 0) return pending;
    return detail.items.filter((i) => !selectedIds.has(i.file_id));
  }, [detail, selectedIds]);

  const cleanupBytes = useMemo(
    () => cleanupCandidates.reduce((sum, i) => sum + (i.file_size || 0), 0),
    [cleanupCandidates]
  );

  const toggleSelect = useCallback((fileId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(fileId)) next.delete(fileId);
      else next.add(fileId);
      return next;
    });
  }, []);

  const handleDecision = async (
    action: "KEEP_SELECTED" | "KEEP_BEST" | "KEEP_ALL" | "SKIP" | "REJECT_AI"
  ) => {
    if (!detail) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.setGroupDecision(detail.group_id, {
        action,
        keep_file_ids: Array.from(selectedIds),
      });
      setMessage(
        `Decision "${action}" saved (${res.cleanup_candidate_count} cleanup candidate(s)).`
      );
      await loadDetail(detail.group_id);
      await loadGroups();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save decision.");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveCleanup = async () => {
    if (!detail) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const ids = cleanupCandidates.map((c) => c.file_id);
      const res = await vaultApi.approveGroupCleanup(detail.group_id, {
        file_ids: ids,
        confirm_override: confirmOverride,
      });
      setConfirmModalOpen(false);
      setConfirmOverride(false);
      setMessage(
        res.message ||
          `Moved ${res.quarantined_count} file(s) to Quarantine batch ${res.batch_id || ""}.`
      );
      await loadDetail(detail.group_id);
      await loadGroups();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setError(`${e.message} Check "Confirm safety override" below to proceed.`);
      } else {
        setError(e instanceof Error ? e.message : "Cleanup approval failed.");
        setConfirmModalOpen(false);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = useCallback(async () => {
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.undoLast();
      setMessage(`Undid last action: ${res.undone_action}`);
      if (detail) await loadDetail(detail.group_id);
      await loadGroups();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Nothing to undo.");
    }
  }, [detail, loadDetail, loadGroups]);

  // Keyboard shortcuts: Space, ArrowLeft/ArrowRight, F, Ctrl+Z
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || compareOpen || confirmModalOpen) return;

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        handleUndo();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        setFocusedIdx((i) => Math.min(Math.max(0, items.length - 1), i + 1));
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        setFocusedIdx((i) => Math.max(0, i - 1));
      } else if (e.key === " " && items[focusedIdx]) {
        e.preventDefault();
        toggleSelect(items[focusedIdx].file_id);
      } else if (e.key.toLowerCase() === "f" && items.length >= 2) {
        e.preventDefault();
        setCompareOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items, focusedIdx, compareOpen, confirmModalOpen, handleUndo, toggleSelect]);

  const comparePair: [GroupItem, GroupItem] | null = useMemo(() => {
    if (items.length < 2) return null;
    const best = items.find((i) => i.file_id === detail?.ai_best_file_id) || items[0];
    const other = items.find((i) => i.file_id !== best.file_id) || items[1];
    return [best, other];
  }, [items, detail]);

  return (
    <div className="max-w-7xl mx-auto space-y-4">
      {/* Header & Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Smart Duplicate Review</h1>
          <p className="text-xs text-slate-400">
            Shortcuts: <kbd className="px-1 bg-vault-card rounded">Space</kbd> select ·{" "}
            <kbd className="px-1 bg-vault-card rounded">←/→</kbd> navigate ·{" "}
            <kbd className="px-1 bg-vault-card rounded">F</kbd> compare ·{" "}
            <kbd className="px-1 bg-vault-card rounded">Ctrl+Z</kbd> undo
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {MATCH_FILTERS.map((f) => (
            <button
              key={f.key}
              onClick={() => {
                setMatchFilter(f.key);
                setGroupIdx(0);
              }}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                matchFilter === f.key
                  ? "bg-vault-accent/20 text-vault-accent border-vault-accent/50"
                  : "bg-vault-surface text-slate-300 border-vault-border hover:bg-vault-card"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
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

      {groups.length === 0 ? (
        <div className="p-10 rounded-xl bg-vault-surface border border-vault-border text-center text-slate-400 text-sm">
          No duplicate groups found for the current filter. Run a local scan from the Dashboard first.
        </div>
      ) : (
        <>
          {/* Group Navigator + Selection Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-vault-surface border border-vault-border">
            <div className="flex items-center gap-2">
              <button
                onClick={() => setGroupIdx((i) => Math.max(0, i - 1))}
                disabled={groupIdx === 0}
                className="p-1.5 rounded-lg bg-vault-card hover:bg-vault-border disabled:opacity-40"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <span className="text-sm font-medium">
                Group {groupIdx + 1} / {groups.length}
              </span>
              <button
                onClick={() => setGroupIdx((i) => Math.min(groups.length - 1, i + 1))}
                disabled={groupIdx >= groups.length - 1}
                className="p-1.5 rounded-lg bg-vault-card hover:bg-vault-border disabled:opacity-40"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
              {detail && (
                <span className="ml-2 px-2 py-0.5 rounded bg-vault-card text-xs font-mono text-vault-accent">
                  {detail.match_type}
                </span>
              )}
              {detail && (
                <span className="px-2 py-0.5 rounded bg-vault-card text-xs text-slate-300">
                  {detail.status}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <button
                onClick={() => setSelectedIds(new Set(items.map((i) => i.file_id)))}
                className="px-2.5 py-1.5 rounded-lg bg-vault-card hover:bg-vault-border"
              >
                Select All
              </button>
              <button
                onClick={() => setSelectedIds(new Set())}
                className="px-2.5 py-1.5 rounded-lg bg-vault-card hover:bg-vault-border"
              >
                Clear Selection
              </button>
              <button
                onClick={() =>
                  setSelectedIds(
                    new Set(items.filter((i) => !selectedIds.has(i.file_id)).map((i) => i.file_id))
                  )
                }
                className="px-2.5 py-1.5 rounded-lg bg-vault-card hover:bg-vault-border"
              >
                Invert Selection
              </button>
              <button
                onClick={() =>
                  detail?.ai_best_file_id && setSelectedIds(new Set([detail.ai_best_file_id]))
                }
                className="px-2.5 py-1.5 rounded-lg bg-amber-500/20 text-amber-300 hover:bg-amber-500/30"
              >
                Best Candidate
              </button>
              {comparePair && (
                <button
                  onClick={() => setCompareOpen(true)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-vault-accent/20 text-vault-accent hover:bg-vault-accent/30"
                >
                  <Maximize2 className="w-3.5 h-3.5" />
                  Compare
                </button>
              )}
            </div>
          </div>

          {/* Virtualized Cards Grid (swipe left/right to switch groups on mobile) */}
          <div
            ref={listParentRef}
            onTouchStart={handleTouchStart}
            onTouchEnd={handleTouchEnd}
            className="max-h-[60vh] overflow-y-auto rounded-xl border border-vault-border bg-vault-surface/50 p-3 touch-pan-y"
          >
            <div
              className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4"
              data-virtual-total={rowVirtualizer.getTotalSize()}
            >
              {items.map((item, idx) => {
                const isSelected = selectedIds.has(item.file_id);
                const isBest = item.file_id === detail?.ai_best_file_id;
                const isFocused = idx === focusedIdx;
                const bd = item.score_breakdown;

                return (
                  <div
                    key={item.file_id}
                    onClick={() => {
                      setFocusedIdx(idx);
                      toggleSelect(item.file_id);
                    }}
                    className={`group relative rounded-xl border p-3 cursor-pointer transition bg-vault-card ${
                      isSelected
                        ? "border-vault-accent ring-1 ring-vault-accent/40"
                        : "border-vault-border hover:border-slate-500"
                    } ${isFocused ? "outline outline-1 outline-slate-400" : ""}`}
                  >
                    {/* Thumbnail / Video Preview */}
                    <div className="relative aspect-video rounded-lg overflow-hidden bg-black/50 mb-2.5 flex items-center justify-center">
                      {item.media_type === "VIDEO" ? (
                        <video
                          src={mediaUrl(item.original_url)}
                          poster={mediaUrl(item.thumbnail_url)}
                          controls
                          preload="metadata"
                          onClick={(e) => e.stopPropagation()}
                          className="w-full h-full object-contain"
                        />
                      ) : (
                        <img
                          src={mediaUrl(item.thumbnail_url)}
                          alt={basename(item.file_path)}
                          className="w-full h-full object-contain"
                          loading="lazy"
                        />
                      )}
                      <div className="absolute top-2 left-2 flex items-center gap-1">
                        {isSelected ? (
                          <CheckSquare className="w-5 h-5 text-vault-accent bg-black/60 rounded" />
                        ) : (
                          <Square className="w-5 h-5 text-slate-300 bg-black/60 rounded" />
                        )}
                      </div>
                      <div className="absolute top-2 right-2 flex flex-wrap gap-1 justify-end">
                        {isBest && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500 text-slate-950">
                            <Award className="w-3 h-3" /> Best ({item.total_score})
                          </span>
                        )}
                        {item.is_raw && (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-purple-500/90 text-white">
                            RAW
                          </span>
                        )}
                        {item.has_gps && (
                          <span
                            className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-sky-600/90 text-white"
                            title="Contains GPS location metadata (privacy indicator only)"
                          >
                            <MapPin className="w-3 h-3" /> GPS
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Metadata */}
                    <div className="space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-medium truncate">
                          {basename(item.file_path)}
                        </span>
                        <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-vault-surface text-slate-300 shrink-0">
                          {item.format || "?"}
                        </span>
                      </div>
                      <div className="text-xs text-slate-400">
                        {item.width || 0}×{item.height || 0} · {formatBytes(item.file_size)} ·{" "}
                        <span className="text-slate-300">{item.user_decision}</span>
                      </div>
                      <div className="text-[11px] text-slate-500 truncate" title={item.file_path}>
                        {item.file_path}
                      </div>
                    </div>

                    {/* Hover Score Breakdown Tooltip */}
                    {bd && (
                      <div className="hidden group-hover:block absolute left-2 right-2 bottom-2 z-20 p-2.5 rounded-lg bg-slate-950/95 border border-vault-border text-[11px] space-y-1 shadow-xl">
                        <div className="font-semibold text-amber-300">
                          Score: {item.total_score} / 100
                        </div>
                        <div className="grid grid-cols-2 gap-x-2 text-slate-300">
                          <span>Res: {bd.resolution?.score ?? 0}/{bd.resolution?.max ?? 35}</span>
                          <span>Sharp: {bd.sharpness?.score ?? 0}/{bd.sharpness?.max ?? 30}</span>
                          <span>Meta: {bd.metadata?.score ?? 0}/{bd.metadata?.max ?? 20}</span>
                          <span>Enc: {bd.encoding?.score ?? 0}/{bd.encoding?.max ?? 15}</span>
                        </div>
                        {bd.summary && <div className="text-slate-400">{bd.summary}</div>}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Action Bar (sticky above mobile bottom nav) */}
          <div className="sticky bottom-14 md:static z-20 flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl bg-vault-surface/95 backdrop-blur border border-vault-border shadow-lg md:shadow-none">
            <div className="flex flex-wrap gap-2">
              <button
                disabled={busy}
                onClick={() => handleDecision("KEEP_SELECTED")}
                className="px-3 py-2 rounded-lg bg-vault-accent text-slate-950 text-xs font-semibold hover:bg-sky-300 disabled:opacity-50"
              >
                Keep Selected ({selectedIds.size})
              </button>
              <button
                disabled={busy}
                onClick={() => handleDecision("KEEP_BEST")}
                className="px-3 py-2 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/40 text-xs font-semibold hover:bg-amber-500/30 disabled:opacity-50"
              >
                Keep Best Candidate
              </button>
              <button
                disabled={busy}
                onClick={() => handleDecision("KEEP_ALL")}
                className="px-3 py-2 rounded-lg bg-vault-card text-slate-200 border border-vault-border text-xs hover:bg-vault-border"
              >
                Keep All
              </button>
              <button
                disabled={busy}
                onClick={() => handleDecision("SKIP")}
                className="px-3 py-2 rounded-lg bg-vault-card text-slate-200 border border-vault-border text-xs hover:bg-vault-border"
              >
                Skip Group
              </button>
              <button
                disabled={busy}
                onClick={() => handleDecision("REJECT_AI")}
                className="px-3 py-2 rounded-lg bg-vault-card text-slate-200 border border-vault-border text-xs hover:bg-vault-border"
              >
                Reject Recommendation
              </button>
              <button
                disabled={busy}
                onClick={handleUndo}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-lg bg-vault-card text-slate-200 border border-vault-border text-xs hover:bg-vault-border"
              >
                <Undo2 className="w-3.5 h-3.5" /> Undo
              </button>
            </div>

            <button
              disabled={busy || cleanupCandidates.length === 0}
              onClick={() => {
                setConfirmOverride(false);
                setConfirmModalOpen(true);
              }}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-vault-danger text-white text-xs font-semibold hover:bg-red-500 disabled:opacity-40"
            >
              <Trash2 className="w-4 h-4" />
              Approve Cleanup ({cleanupCandidates.length})
            </button>
          </div>
        </>
      )}

      {/* Side-by-Side Comparison Modal */}
      {compareOpen && comparePair && (
        <CompareModal
          left={comparePair[0]}
          right={comparePair[1]}
          onClose={() => setCompareOpen(false)}
        />
      )}

      {/* Cleanup Confirmation Modal */}
      {confirmModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-xl bg-vault-surface border border-vault-border p-5 space-y-4">
            <div className="flex items-center gap-2 text-amber-400 font-semibold">
              <AlertTriangle className="w-5 h-5" />
              Confirm Quarantine Cleanup
            </div>
            <p className="text-sm text-slate-300">
              You are about to move <strong>{cleanupCandidates.length} file(s)</strong> (
              <strong>{formatMB(cleanupBytes)}</strong>) to the reversible Quarantine Vault. Nothing
              is permanently deleted.
            </p>
            <label className="flex items-start gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={confirmOverride}
                onChange={(e) => setConfirmOverride(e.target.checked)}
                className="mt-0.5"
              />
              <span className="inline-flex items-center gap-1">
                <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
                Confirm safety override (required if selection includes RAW or last remaining copy)
              </span>
            </label>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setConfirmModalOpen(false)}
                className="px-4 py-2 rounded-lg bg-vault-card text-sm hover:bg-vault-border"
              >
                Cancel
              </button>
              <button
                disabled={busy}
                onClick={handleApproveCleanup}
                className="px-4 py-2 rounded-lg bg-vault-danger text-white text-sm font-semibold hover:bg-red-500 disabled:opacity-50"
              >
                Move to Quarantine
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
