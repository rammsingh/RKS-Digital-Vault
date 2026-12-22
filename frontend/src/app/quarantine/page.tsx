"use client";

import { useCallback, useEffect, useState } from "react";
import { RotateCcw, ShieldCheck, Undo2 } from "lucide-react";
import { QuarantineBatch, vaultApi } from "@/lib/api";
import { formatDate } from "@/lib/format";

export default function QuarantinePage() {
  const [batches, setBatches] = useState<QuarantineBatch[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadBatches = useCallback(async () => {
    setError(null);
    try {
      const res = await vaultApi.listQuarantineBatches();
      setBatches(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load quarantine batches.");
    }
  }, []);

  useEffect(() => {
    loadBatches();
  }, [loadBatches]);

  const handleRestore = async (batchId: string) => {
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.restoreBatch(batchId);
      setMessage(`Restored ${res.restored_count} file(s) from ${batchId} (no-overwrite enabled).`);
      await loadBatches();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Restore failed.");
    }
  };

  const handleUndo = async () => {
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.undoLast();
      setMessage(`Undid last action: ${res.undone_action}`);
      await loadBatches();
    } catch (e) {
      setError(e instanceof Error ? e.message : "No undoable action available.");
    }
  };

  return (
    <div className="max-w-6xl mx-auto space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Quarantine Manager</h1>
          <p className="text-xs text-slate-400">
            Reversible batches with SHA-256 verified manifest.json recovery and no-overwrite restore.
          </p>
        </div>
        <button
          onClick={handleUndo}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-sm hover:bg-vault-border"
        >
          <Undo2 className="w-4 h-4" />
          Undo Last Action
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

      {batches.length === 0 ? (
        <div className="p-10 rounded-xl bg-vault-surface border border-vault-border text-center text-slate-400 text-sm">
          <ShieldCheck className="w-8 h-8 mx-auto mb-2 text-vault-success" />
          No quarantine batches yet. Your photo library is untouched.
        </div>
      ) : (
        <div className="space-y-3">
          {batches.map((b) => (
            <div
              key={b.batch_id}
              className="p-4 rounded-xl bg-vault-surface border border-vault-border flex flex-col md:flex-row md:items-center justify-between gap-3"
            >
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-sm">{b.batch_id}</span>
                  <span
                    className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                      b.status === "RESTORED"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-amber-500/20 text-amber-300"
                    }`}
                  >
                    {b.status}
                  </span>
                </div>
                <div className="text-xs text-slate-400">
                  Created: {formatDate(b.created_at)} · Items: {b.item_count} (Moved:{" "}
                  {b.moved_count}, Restored: {b.restored_count}, Locked: {b.failed_locked_count})
                </div>
                <div className="text-[11px] text-slate-500 truncate" title={b.manifest_path}>
                  Manifest: {b.manifest_path}
                </div>
              </div>
              {b.moved_count > 0 && (
                <button
                  onClick={() => handleRestore(b.batch_id)}
                  className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg bg-vault-success/20 text-emerald-300 border border-emerald-500/40 text-xs font-semibold hover:bg-emerald-500/30 shrink-0"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  One-Click Restore Batch
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
