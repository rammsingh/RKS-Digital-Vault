"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, KeyRound, Settings, ShieldCheck } from "lucide-react";
import { API_BASE, vaultApi } from "@/lib/api";

interface LicenseState {
  tier: "FREE" | "PERSONAL_LIFETIME" | "BUSINESS_LIFETIME";
  customer_name: string | null;
  email: string | null;
  issued_at: string | null;
  valid: boolean;
  max_local_files: number | null;
  config: {
    vault_data_dir: string;
    default_quarantine_dir: string;
    cool_drive_path: string;
  };
}

export default function SettingsPage() {
  const [status, setStatus] = useState<LicenseState | null>(null);
  const [licenseKey, setLicenseKey] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const s = await vaultApi.getLicenseStatus();
      setStatus(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load license status.");
    }
  }, []);

  useEffect(() => {
    loadStatus();
  }, [loadStatus]);

  const handleActivate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const res = await vaultApi.activateLicense(licenseKey.trim());
      setMessage(`License activated: ${res.tier} (${res.customer_name || "Licensed User"}).`);
      setLicenseKey("");
      await loadStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid license key.");
    }
  };

  const handleDeactivate = async () => {
    setError(null);
    setMessage(null);
    try {
      await vaultApi.deactivateLicense();
      setMessage("License deactivated. Reverted to FREE tier (quarantine restore remains free).");
      await loadStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Deactivation failed.");
    }
  };

  const tierBadgeClass =
    status?.tier === "BUSINESS_LIFETIME"
      ? "bg-purple-500/20 text-purple-300 border-purple-400/50"
      : status?.tier === "PERSONAL_LIFETIME"
      ? "bg-amber-500/20 text-amber-300 border-amber-400/50"
      : "bg-slate-700/50 text-slate-200 border-slate-500/50";

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2">
          <Settings className="w-6 h-6 text-vault-accent" />
          Settings &amp; License
        </h1>
        <p className="text-xs text-slate-400">
          100% offline Ed25519 lifetime license verification. No phone-home server required.
        </p>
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

      {/* License Status Card */}
      <section className="p-5 rounded-xl bg-vault-surface border border-vault-border space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-semibold text-sm">
            <KeyRound className="w-4 h-4 text-amber-400" />
            Active License
          </div>
          {status && (
            <span className={`px-3 py-1 rounded-full text-xs font-semibold border ${tierBadgeClass}`}>
              {status.tier}
            </span>
          )}
        </div>

        {status && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs text-slate-300">
            <div>
              <span className="text-slate-400">Customer:</span>{" "}
              {status.customer_name || "Free Community User"}
            </div>
            <div>
              <span className="text-slate-400">Email:</span> {status.email || "—"}
            </div>
            <div>
              <span className="text-slate-400">Scan Limit:</span>{" "}
              {status.max_local_files ? `${status.max_local_files.toLocaleString()} files` : "Unlimited"}
            </div>
            <div>
              <span className="text-slate-400">Signature Status:</span>{" "}
              <span className={status.valid ? "text-emerald-300" : "text-red-300"}>
                {status.valid ? "Verified Offline" : "Invalid / Tampered"}
              </span>
            </div>
          </div>
        )}

        <form onSubmit={handleActivate} className="space-y-3 pt-2 border-t border-vault-border">
          <label className="block text-xs text-slate-400">
            Activate Offline Lifetime License Key
          </label>
          <textarea
            value={licenseKey}
            onChange={(e) => setLicenseKey(e.target.value)}
            rows={2}
            placeholder="RKSV1.<payload>.<signature>"
            className="w-full px-3 py-2 rounded-lg bg-vault-card border border-vault-border text-xs font-mono focus:outline-none focus:border-vault-accent"
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={!licenseKey.trim()}
              className="px-4 py-2 rounded-lg bg-vault-accent text-slate-950 text-xs font-semibold hover:bg-sky-300 disabled:opacity-50"
            >
              Activate License
            </button>
            {status && status.tier !== "FREE" && (
              <button
                type="button"
                onClick={handleDeactivate}
                className="px-4 py-2 rounded-lg bg-vault-card border border-vault-border text-xs text-slate-300 hover:bg-vault-border"
              >
                Deactivate
              </button>
            )}
          </div>
        </form>
      </section>

      {/* Configurable Paths */}
      <section className="p-5 rounded-xl bg-vault-surface border border-vault-border space-y-3">
        <div className="flex items-center gap-2 font-semibold text-sm">
          <ShieldCheck className="w-4 h-4 text-vault-success" />
          Storage &amp; Safety Paths (from .env)
        </div>
        <div className="space-y-2 text-xs font-mono">
          <div className="p-2.5 rounded-lg bg-vault-card border border-vault-border">
            <span className="text-slate-400">VAULT_DATA_DIR:</span>{" "}
            {status?.config.vault_data_dir || "%LOCALAPPDATA%/RKS_Digital_Vault"}
          </div>
          <div className="p-2.5 rounded-lg bg-vault-card border border-vault-border">
            <span className="text-slate-400">DEFAULT_QUARANTINE_DIR:</span>{" "}
            {status?.config.default_quarantine_dir || "<drive_root>/.rks_vault_quarantine/"}
          </div>
          <div className="p-2.5 rounded-lg bg-vault-card border border-vault-border">
            <span className="text-slate-400">COOL_DRIVE_PATH:</span>{" "}
            {status?.config.cool_drive_path || "(not configured)"}
          </div>
        </div>
      </section>

      {/* Priority Audit Export (Business Tier) */}
      <section className="p-5 rounded-xl bg-vault-surface border border-vault-border space-y-3">
        <div className="flex items-center gap-2 font-semibold text-sm">
          <Download className="w-4 h-4 text-purple-400" />
          Audit Log Export (Business Lifetime)
        </div>
        <p className="text-xs text-slate-400">
          Export the complete immutable <code>decision_audit_log</code> for compliance and backup.
        </p>
        <div className="flex flex-wrap gap-2">
          <a
            href={`${API_BASE}/api/audit/export?format=csv`}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-purple-500/20 text-purple-200 border border-purple-400/40 text-xs font-semibold hover:bg-purple-500/30"
          >
            <Download className="w-3.5 h-3.5" />
            Export CSV
          </a>
          <a
            href={`${API_BASE}/api/audit/export?format=json`}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-vault-card border border-vault-border text-xs hover:bg-vault-border"
          >
            <Download className="w-3.5 h-3.5" />
            Export JSON
          </a>
        </div>
      </section>
    </div>
  );
}
