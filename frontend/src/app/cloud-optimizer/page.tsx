"use client";

import { useState } from "react";
import { Cloud, HardDriveDownload, RefreshCw, ShieldCheck } from "lucide-react";
import { GDriveCandidate, GDriveReport, vaultApi } from "@/lib/api";
import { formatBytes } from "@/lib/format";

type SourceProvider = "gdrive" | "onedrive";
type CoolDestination = "local" | "azure_cool" | "onelake";

export default function CloudOptimizerPage() {
  const [provider, setProvider] = useState<SourceProvider>("gdrive");
  const [destination, setDestination] = useState<CoolDestination>("local");

  const [secretsPath, setSecretsPath] = useState("");
  const [tokenPath, setTokenPath] = useState("");
  const [msClientId, setMsClientId] = useState("");
  const [msTenantId, setMsTenantId] = useState("common");
  const [coolDriveRoot, setCoolDriveRoot] = useState("");

  const [connected, setConnected] = useState<Record<SourceProvider, boolean>>({
    gdrive: false,
    onedrive: false,
  });
  const [report, setReport] = useState<GDriveReport | null>(null);
  const [activeTab, setActiveTab] = useState<"exact_duplicates" | "old_files" | "cold_files">(
    "exact_duplicates"
  );
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      if (provider === "gdrive") {
        const res = await vaultApi.connectGDrive({
          client_secrets_path: secretsPath || undefined,
          token_path: tokenPath || undefined,
          cool_drive_root: coolDriveRoot || undefined,
        });
        setConnected((c) => ({ ...c, gdrive: res.connected }));
        setMessage("Google Drive connected.");
      } else {
        const res = await vaultApi.connectOneDrive({
          client_id: msClientId || undefined,
          tenant_id: msTenantId || undefined,
          cool_drive_root: coolDriveRoot || undefined,
          destination_type: destination,
        });
        setConnected((c) => ({ ...c, onedrive: res.connected }));
        setMessage("Microsoft OneDrive connected.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connection failed.");
    }
  };

  const handleScan = async () => {
    setError(null);
    setMessage(null);
    try {
      if (provider === "gdrive") {
        const res = await vaultApi.scanGDrive();
        const rep = await vaultApi.getGDriveReport(12, 12);
        setReport(rep);
        setMessage(`Google Drive metadata scan complete: ${res.scanned_count} files inspected (0 downloaded).`);
      } else {
        const res = await vaultApi.scanOneDrive();
        const rep = await vaultApi.getOneDriveReport(12, 12);
        setReport(rep);
        setMessage(`OneDrive metadata scan complete: ${res.scanned_count} files inspected (0 downloaded).`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Metadata scan failed.");
    }
  };

  const handleOffload = async (item: GDriveCandidate) => {
    setError(null);
    setMessage(null);
    try {
      if (provider === "gdrive") {
        const res = await vaultApi.approveGDriveOffload({
          file_meta: item as unknown as Record<string, unknown>,
          user_confirmed: true,
          cool_drive_root: coolDriveRoot || undefined,
        });
        setMessage(
          `Offloaded "${item.name}" to ${res.cool_drive_path} and moved Google Drive copy to Trash.`
        );
      } else {
        const res = await vaultApi.approveOneDriveOffload({
          file_meta: item as unknown as Record<string, unknown>,
          user_confirmed: true,
          destination_type: destination,
          cool_drive_root: coolDriveRoot || undefined,
        });
        setMessage(
          `Offloaded "${item.name}" to ${res.cool_drive_path} and moved OneDrive copy to Recycle Bin.`
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Offload failed.");
    }
  };

  const activeCandidates = report?.candidates?.[activeTab] ?? [];

  return (
    <div className="max-w-6xl mx-auto space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Cloud Storage Optimizer</h1>
        <p className="text-xs text-slate-400">
          Metadata-only scans across Google Drive and Microsoft OneDrive. Verified offload copies to Cool Drive, checks MD5/SHA-256, and moves cloud copies to Trash/Recycle Bin (never permanent delete).
        </p>
      </div>

      {/* Source Provider Tabs */}
      <div className="flex flex-wrap gap-2">
        <button
          onClick={() => {
            setProvider("gdrive");
            setReport(null);
            setMessage(null);
            setError(null);
          }}
          className={`min-h-[40px] px-4 py-2 rounded-lg text-sm font-semibold border transition touch-manipulation ${
            provider === "gdrive"
              ? "bg-vault-accent/20 text-vault-accent border-vault-accent"
              : "bg-vault-surface text-slate-300 border-vault-border hover:bg-vault-card"
          }`}
        >
          Google Drive
        </button>
        <button
          onClick={() => {
            setProvider("onedrive");
            setReport(null);
            setMessage(null);
            setError(null);
          }}
          className={`min-h-[40px] px-4 py-2 rounded-lg text-sm font-semibold border transition touch-manipulation ${
            provider === "onedrive"
              ? "bg-vault-accent/20 text-vault-accent border-vault-accent"
              : "bg-vault-surface text-slate-300 border-vault-border hover:bg-vault-card"
          }`}
        >
          Microsoft OneDrive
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

      {/* Connection & Cool Drive Destination Selector */}
      <form
        onSubmit={handleConnect}
        className="p-4 rounded-xl bg-vault-surface border border-vault-border space-y-4"
      >
        <div className="flex items-center gap-2 font-semibold text-sm">
          <Cloud className="w-4 h-4 text-sky-400" />
          Connect {provider === "gdrive" ? "Google Drive" : "Microsoft OneDrive"}
        </div>

        <div className="space-y-1.5">
          <div className="text-xs text-slate-400">Cool Drive Destination</div>
          <div className="flex flex-wrap gap-2">
            {(
              [
                { key: "local", label: "Local External Drive" },
                { key: "azure_cool", label: "Azure Cool Tier" },
                { key: "onelake", label: "Microsoft OneLake" },
              ] as const
            ).map((d) => (
              <button
                key={d.key}
                type="button"
                onClick={() => setDestination(d.key)}
                className={`min-h-[38px] px-3 py-1.5 rounded-lg text-xs font-medium border touch-manipulation ${
                  destination === d.key
                    ? "bg-sky-500/20 text-sky-300 border-sky-400"
                    : "bg-vault-card text-slate-300 border-vault-border"
                }`}
              >
                {d.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {provider === "gdrive" ? (
            <>
              <input
                value={secretsPath}
                onChange={(e) => setSecretsPath(e.target.value)}
                placeholder="client_secrets.json path (optional if connected)"
                className="px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs"
              />
              <input
                value={tokenPath}
                onChange={(e) => setTokenPath(e.target.value)}
                placeholder="token.json path (optional if connected)"
                className="px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs"
              />
            </>
          ) : (
            <>
              <input
                value={msClientId}
                onChange={(e) => setMsClientId(e.target.value)}
                placeholder="MS_CLIENT_ID (optional if in .env)"
                className="px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs"
              />
              <input
                value={msTenantId}
                onChange={(e) => setMsTenantId(e.target.value)}
                placeholder="MS_TENANT_ID (default: common)"
                className="px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs"
              />
            </>
          )}
          <input
            value={coolDriveRoot}
            onChange={(e) => setCoolDriveRoot(e.target.value)}
            placeholder={
              destination === "local"
                ? "Cool Drive folder (e.g. E:\\CoolDrive)"
                : "Configured via .env credentials"
            }
            disabled={destination !== "local"}
            className="px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs disabled:opacity-50"
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            className="min-h-[40px] px-4 py-2 rounded-lg bg-vault-accent text-slate-950 text-xs font-semibold hover:bg-sky-300 touch-manipulation"
          >
            {connected[provider]
              ? "Connected"
              : provider === "gdrive"
              ? "Connect Google Drive"
              : "Connect OneDrive"}
          </button>
          <button
            type="button"
            onClick={handleScan}
            className="inline-flex items-center gap-1.5 min-h-[40px] px-4 py-2 rounded-lg bg-vault-card border border-vault-border text-xs hover:bg-vault-border touch-manipulation"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Run Metadata Scan
          </button>
        </div>
      </form>

      {/* Optimization Report */}
      {report && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {(
              [
                {
                  key: "exact_duplicates",
                  label: "Exact Duplicates",
                  stat: report.categories.exact_duplicates,
                },
                { key: "old_files", label: "Old Files (>12 mo)", stat: report.categories.old_files },
                {
                  key: "cold_files",
                  label: "Less-Used (>50 MB)",
                  stat: report.categories.cold_files,
                },
              ] as const
            ).map((cat) => (
              <button
                key={cat.key}
                onClick={() => setActiveTab(cat.key)}
                className={`p-4 rounded-xl border text-left transition touch-manipulation ${
                  activeTab === cat.key
                    ? "bg-vault-accent/15 border-vault-accent"
                    : "bg-vault-surface border-vault-border hover:border-slate-500"
                }`}
              >
                <div className="text-xs text-slate-400">{cat.label}</div>
                <div className="text-2xl font-bold mt-1">{cat.stat.gb.toFixed(2)} GB</div>
                <div className="text-xs text-slate-400">{cat.stat.count} file(s)</div>
              </button>
            ))}
          </div>

          <div className="rounded-xl bg-vault-surface border border-vault-border divide-y divide-vault-border mb-16 md:mb-0">
            {activeCandidates.length === 0 ? (
              <div className="p-6 text-center text-sm text-slate-400">
                <ShieldCheck className="w-6 h-6 mx-auto mb-1 text-vault-success" />
                No candidates in this category.
              </div>
            ) : (
              activeCandidates.map((item) => (
                <div
                  key={item.id}
                  className="p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 touch-manipulation"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-medium truncate">{item.name}</div>
                    <div className="text-xs text-slate-400">
                      {formatBytes(item.size_bytes ?? Number(item.size || 0))} · Hash:{" "}
                      <span className="font-mono">{item.md5Checksum || "—"}</span>
                    </div>
                  </div>
                  <button
                    onClick={() => handleOffload(item)}
                    className="inline-flex items-center justify-center gap-1.5 min-h-[40px] px-4 py-2 rounded-lg bg-vault-accent/20 text-vault-accent border border-vault-accent/40 text-xs font-semibold hover:bg-vault-accent/30 active:scale-95 transition shrink-0"
                  >
                    <HardDriveDownload className="w-4 h-4" />
                    Approve Offload
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
