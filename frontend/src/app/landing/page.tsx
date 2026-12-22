import Link from "next/link";
import {
  ArrowRight,
  Check,
  Cloud,
  Cpu,
  Film,
  HardDrive,
  KeyRound,
  ShieldCheck,
  Smartphone,
  Sparkles,
} from "lucide-react";

const FEATURES = [
  {
    icon: ShieldCheck,
    title: "Zero Permanent Deletion",
    desc: "Every cleanup moves files into an atomic, SHA-256 verified Quarantine Vault with manifest.json recovery and no-overwrite restores.",
  },
  {
    icon: Cpu,
    title: "Built for 3–5 TB Libraries",
    desc: "Resume-capable ProcessPoolExecutor scanning, SQLite WAL mode with 500-row batch commits, and BK-Tree perceptual grouping.",
  },
  {
    icon: Sparkles,
    title: "Transparent 100-Point Scoring",
    desc: "OpenCV sharpness, normalized resolution, EXIF completeness, and encoding quality — with zero GPS bonus and corrupt files scored 0.",
  },
  {
    icon: Film,
    title: "Video Duplicate Engine",
    desc: "FFprobe metadata checks, 3-keyframe pHash extraction, instant HTTP Range seeking previews, and bitrate/codec scoring.",
  },
  {
    icon: Cloud,
    title: "Google Drive & OneDrive Optimizer",
    desc: "Metadata-only cloud scans with verified offload to Local External Drives, Azure Cool Tier, or Microsoft Fabric OneLake.",
  },
  {
    icon: Smartphone,
    title: "Mobile-Ready PWA",
    desc: "Install on Android or iOS over your local Wi-Fi. Swipe through duplicate groups and approve cleanups with touch-friendly controls.",
  },
];

const TIERS = [
  {
    name: "FREE",
    price: "$0",
    note: "Forever free for safety",
    features: [
      "Local scan up to 5,000 files",
      "Reversible Local Quarantine",
      "Unlimited Quarantine Restore",
      "Basic Duplicate Review",
    ],
    cta: "Launch App",
    href: "/",
    highlight: false,
  },
  {
    name: "PERSONAL_LIFETIME",
    price: "One-Time",
    note: "No subscriptions. 100% offline key.",
    features: [
      "Unlimited local photos & videos",
      "FFmpeg Video Duplicate Engine",
      "Opt-in OpenCLIP Deep AI Scan",
      "Google Drive & OneDrive Optimizer",
      "Local External Cool Drive offload",
    ],
    cta: "Activate License",
    href: "/settings",
    highlight: true,
  },
  {
    name: "BUSINESS_LIFETIME",
    price: "One-Time",
    note: "For studios, teams & archiving",
    features: [
      "Everything in Personal Lifetime",
      "Azure Blob Cool / Archive Tier",
      "Microsoft Fabric OneLake Target",
      "Priority Audit Log Export (CSV/JSON)",
    ],
    cta: "Configure in Settings",
    href: "/settings",
    highlight: false,
  },
];

export default function LandingPage() {
  return (
    <div className="max-w-6xl mx-auto space-y-16 py-6 md:py-10">
      {/* Hero */}
      <section className="text-center space-y-6 py-8 md:py-14 px-4 rounded-2xl bg-gradient-to-b from-vault-surface to-vault-bg border border-vault-border">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-vault-accent/15 border border-vault-accent/40 text-vault-accent text-xs font-semibold">
          <HardDrive className="w-3.5 h-3.5" />
          RKS Digital Vault v0.3.0 · Local-First for Windows 11
        </div>
        <h1 className="text-3xl md:text-5xl font-bold tracking-tight max-w-3xl mx-auto leading-tight">
          Reclaim Terabytes of Duplicate Photos &amp; Videos —{" "}
          <span className="text-vault-accent">Safely &amp; Reversibly.</span>
        </h1>
        <p className="text-sm md:text-base text-slate-400 max-w-2xl mx-auto">
          Your original photo folders stay untouched. Powered by parallel hashing, transparent
          100-point Best Candidate scoring, SHA-256 verified Quarantine, and offline Ed25519
          lifetime licensing.
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
          <Link
            href="/"
            className="inline-flex items-center gap-2 px-6 py-3 rounded-xl bg-vault-accent text-slate-950 font-semibold text-sm hover:bg-sky-300 transition"
          >
            Open Dashboard
            <ArrowRight className="w-4 h-4" />
          </Link>
          <Link
            href="/review"
            className="inline-flex items-center gap-2 px-6 py-3 rounded-xl bg-vault-card border border-vault-border text-slate-100 font-semibold text-sm hover:bg-vault-border transition"
          >
            Review Duplicates
          </Link>
        </div>
      </section>

      {/* Feature Grid */}
      <section className="space-y-6">
        <div className="text-center">
          <h2 className="text-2xl font-bold">Engineered for Zero Regret</h2>
          <p className="text-sm text-slate-400 mt-1">
            Strict safety locks at every layer — from Windows long-path scanning to cloud Trash verification.
          </p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {FEATURES.map(({ icon: Icon, title, desc }) => (
            <div
              key={title}
              className="p-5 rounded-xl bg-vault-surface border border-vault-border space-y-2.5"
            >
              <div className="w-9 h-9 rounded-lg bg-vault-accent/15 flex items-center justify-center text-vault-accent">
                <Icon className="w-5 h-5" />
              </div>
              <h3 className="font-semibold text-base">{title}</h3>
              <p className="text-xs text-slate-400 leading-relaxed">{desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Licensing Tiers */}
      <section className="space-y-6">
        <div className="text-center space-y-1">
          <div className="inline-flex items-center gap-1.5 text-xs text-amber-400 font-semibold">
            <KeyRound className="w-3.5 h-3.5" />
            Offline Ed25519 Lifetime Licensing
          </div>
          <h2 className="text-2xl font-bold">Pay Once. Own Forever.</h2>
          <p className="text-sm text-slate-400">
            No phone-home servers. Local quarantine restore stays free on every tier.
          </p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {TIERS.map((tier) => (
            <div
              key={tier.name}
              className={`p-6 rounded-xl border flex flex-col gap-4 ${
                tier.highlight
                  ? "bg-vault-surface border-vault-accent ring-1 ring-vault-accent/30"
                  : "bg-vault-surface border-vault-border"
              }`}
            >
              <div>
                <div className="text-xs font-mono text-vault-accent">{tier.name}</div>
                <div className="text-2xl font-bold mt-1">{tier.price}</div>
                <div className="text-xs text-slate-400">{tier.note}</div>
              </div>
              <ul className="space-y-2 flex-1">
                {tier.features.map((feat) => (
                  <li key={feat} className="flex items-start gap-2 text-xs text-slate-300">
                    <Check className="w-4 h-4 text-vault-success shrink-0" />
                    <span>{feat}</span>
                  </li>
                ))}
              </ul>
              <Link
                href={tier.href}
                className={`text-center py-2.5 rounded-lg text-xs font-semibold transition ${
                  tier.highlight
                    ? "bg-vault-accent text-slate-950 hover:bg-sky-300"
                    : "bg-vault-card border border-vault-border text-slate-200 hover:bg-vault-border"
                }`}
              >
                {tier.cta}
              </Link>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
