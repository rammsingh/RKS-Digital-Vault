"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  Cloud,
  FolderOpen,
  HardDrive,
  Images,
  Play,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { vaultApi } from "@/lib/api";

export default function DashboardPage() {
  const [scanPath, setScanPath] = useState("");
  const [useDeepAi, setUseDeepAi] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scanProgress, setScanProgress] = useState<string | null>(null);
  const [pendingGroups, setPendingGroups] = useState(0);
  const [totalFiles, setTotalFiles] = useState(0);
  const [quarantineBatches, setQuarantineBatches] = useState(0);
  const [quarantineItems, setQuarantineItems] = useState(0);
  const [gdriveRecoverableGb, setGdriveRecoverableGb] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadStats = useCallback(async () => {
    setError(null);
    try {
      const [groupsRes, filesRes, qRes] = await Promise.all([
        vaultApi.listGroups({ status: "PENDING_REVIEW", limit: 1 }),
        vaultApi.listFiles({ limit: 1 }),
        vaultApi.listQuarantineBatches(),
      ]);
      setPendingGroups(groupsRes.total);
      setTotalFiles(filesRes.total);
      setQuarantineBatches(qRes.items.length);
      setQuarantineItems(
        qRes.items.reduce((acc, b) => acc + (b.moved_count || 0), 0)
      );

      try {
        const gReport = await vaultApi.getGDriveReport(12, 12);
        setGdriveRecoverableGb(gReport.total_unique_recoverable_gb);
      } catch {
        setGdriveRecoverableGb(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not connect to backend API.");
    }
  }, []);

  useEffect(() => {
    loadStats();
  }, [loadStats]);

  const handleStartScan = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scanPath.trim()) return;
    setScanning(true);
    setError(null);
    setScanProgress("Scanning folder, generating WebP thumbnails, grouping & scoring...");
    try {
      const res = await vaultApi.startLocalScan(scanPath.trim(), 8, useDeepAi);
      const aiNote = res.deep_ai
        ? res.deep_ai.skipped
          ? ` (OpenCLIP skipped: ${res.deep_ai.reason})`
          : ` (OpenCLIP found ${res.deep_ai.clip_groups_created ?? 0} deep match groups)`
        : "";
      setScanProgress(
        `Done: ${res.processed_files} processed, ${res.skipped_files} skipped (unchanged), ${
          res.grouping?.groups_created ?? 0
        } duplicate groups found.${aiNote}`
      );
      await loadStats();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scan failed");
      setScanProgress(null);
    } finally {
      setScanning(false);
    }
  };

  return (
    <div className="max-w-6xl mx-auto space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Dashboard</h1>
          <p className="text-sm text-slate-400">
            Local-first photo deduplication, safe quarantine, and cloud storage optimization.
          </p>
        </div>
        <button
          onClick={loadStats}
          className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-sm hover:bg-vault-border/50"
        >
          <RefreshCw className="w-4 h-4" />
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-200 text-sm">
          {error}
        </div>
      )}

      {/* Stat Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="p-4 rounded-xl bg-vault-surface border border-vault-border">
          <div className="flex items-center gap-2 text-xs text-slate-400 mb-2">
            <HardDrive className="w-4 h-4 text-vault-accent" />
            Indexed Local Files
          </div>
          <div className="text-3xl font-bold">{totalFiles.toLocaleString()}</div>
        </div>

        <Link
          href="/review"
          className="p-4 rounded-xl bg-vault-surface border border-vault-border hover:border-vault-accent/60 transition"
        >
          <div className="flex items-center gap-2 text-xs text-slate-400 mb-2">
            <Images className="w-4 h-4 text-vault-warning" />
            Pending Duplicate Groups
          </div>
          <div className="text-3xl font-bold">{pendingGroups.toLocaleString()}</div>
        </Link>

        <Link
          href="/quarantine"
          className="p-4 rounded-xl bg-vault-surface border border-vault-border hover:border-vault-accent/60 transition"
        >
          <div className="flex items-center gap-2 text-xs text-slate-400 mb-2">
            <ShieldCheck className="w-4 h-4 text-vault-success" />
            Quarantine (Active)
          </div>
          <div className="text-3xl font-bold">{quarantineItems.toLocaleString()}</div>
          <div className="text-xs text-slate-400 mt-1">{quarantineBatches} batch(es)</div>
        </Link>

        <Link
          href="/cloud-optimizer"
          className="p-4 rounded-xl bg-vault-surface border border-vault-border hover:border-vault-accent/60 transition"
        >
          <div className="flex items-center gap-2 text-xs text-slate-400 mb-2">
            <Cloud className="w-4 h-4 text-sky-400" />
            Google Drive Recoverable
          </div>
          <div className="text-3xl font-bold">
            {gdriveRecoverableGb !== null ? `${gdriveRecoverableGb.toFixed(2)} GB` : "—"}
          </div>
          <div className="text-xs text-slate-400 mt-1">
            {gdriveRecoverableGb !== null ? "From latest metadata scan" : "Connect to scan"}
          </div>
        </Link>
      </div>

      {/* Local Scan Launcher */}
      <section className="p-5 rounded-xl bg-vault-surface border border-vault-border space-y-4">
        <div className="flex items-center gap-2">
          <FolderOpen className="w-5 h-5 text-vault-accent" />
          <h2 className="font-semibold text-base">Local Folder Scan</h2>
        </div>
        <p className="text-xs text-slate-400">
          Resume-capable scan using Windows long-path safety. User photo folders are never modified; WebP thumbnails and SQLite DB live in{" "}
          <code className="text-slate-300">%LOCALAPPDATA%/RKS_Digital_Vault/</code>.
        </p>

        <form onSubmit={handleStartScan} className="flex flex-col sm:flex-row gap-3">
          <input
            type="text"
            value={scanPath}
            onChange={(e) => setScanPath(e.target.value)}
            placeholder="e.g. D:\Photos\2026_Archive"
            className="flex-1 px-3 py-2.5 rounded-lg bg-vault-card border border-vault-border text-sm focus:outline-none focus:border-vault-accent"
          />
          <button
            type="submit"
            disabled={scanning || !scanPath.trim()}
            className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-lg bg-vault-accent text-slate-950 font-semibold text-sm hover:bg-sky-300 disabled:opacity-50"
          >
            <Play className="w-4 h-4" />
            {scanning ? "Scanning..." : "Start Scan"}
          </button>
        </form>

        <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={useDeepAi}
            onChange={(e) => setUseDeepAi(e.target.checked)}
          />
          Deep AI Scan (OpenCLIP ViT-B-32) — optional for heavily cropped, rotated, or color-graded photos
        </label>

        {(scanning || scanProgress) && (
          <div className="space-y-2">
            <div className="w-full h-2 rounded-full bg-vault-card overflow-hidden">
              <div
                className={`h-full bg-vault-accent transition-all duration-300 ${
                  scanning ? "w-2/3 animate-pulse" : "w-full"
                }`}
              />
            </div>
            <div className="text-xs text-slate-300">{scanProgress}</div>
          </div>
        )}
      </section>
    </div>
  );
}
