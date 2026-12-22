"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Cloud,
  FolderSearch,
  HardDrive,
  Images,
  LayoutDashboard,
  Menu,
  Settings,
  ShieldCheck,
  X,
} from "lucide-react";
import { useState } from "react";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/review", label: "Duplicate Review", icon: Images },
  { href: "/files", label: "File Explorer", icon: FolderSearch },
  { href: "/quarantine", label: "Quarantine", icon: ShieldCheck },
  { href: "/cloud-optimizer", label: "Cloud Optimizer", icon: Cloud },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-vault-bg">
      {/* Mobile Header */}
      <header className="md:hidden sticky top-0 z-40 flex items-center justify-between px-4 py-3 bg-vault-surface border-b border-vault-border">
        <div className="flex items-center gap-2 font-semibold text-sm">
          <HardDrive className="w-5 h-5 text-vault-accent" />
          <span>RKS Digital Vault</span>
        </div>
        <button
          onClick={() => setMobileOpen((v) => !v)}
          className="p-2 rounded-lg hover:bg-vault-card text-slate-300"
          aria-label="Toggle Menu"
        >
          {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
        </button>
      </header>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="md:hidden fixed inset-0 z-30 bg-black/60" onClick={() => setMobileOpen(false)}>
          <nav
            className="w-64 h-full bg-vault-surface border-r border-vault-border p-4 pt-16 flex flex-col gap-1"
            onClick={(e) => e.stopPropagation()}
          >
            {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
              const active = pathname === href;
              return (
                <Link
                  key={href}
                  href={href}
                  onClick={() => setMobileOpen(false)}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition ${
                    active
                      ? "bg-vault-accent/15 text-vault-accent border border-vault-accent/30"
                      : "text-slate-300 hover:bg-vault-card"
                  }`}
                >
                  <Icon className="w-4 h-4" />
                  {label}
                </Link>
              );
            })}
          </nav>
        </div>
      )}

      {/* Desktop Sidebar */}
      <aside className="hidden md:flex md:flex-col md:w-60 shrink-0 bg-vault-surface border-r border-vault-border p-4">
        <div className="flex items-center gap-2.5 px-2 py-2 mb-6">
          <HardDrive className="w-6 h-6 text-vault-accent" />
          <div>
            <div className="font-semibold text-sm leading-tight">RKS Digital Vault</div>
            <div className="text-[11px] text-slate-400">v0.2 Local-First</div>
          </div>
        </div>
        <nav className="flex flex-col gap-1 flex-1">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active = pathname === href;
            return (
              <Link
                key={href}
                href={href}
                className={`flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition ${
                  active
                    ? "bg-vault-accent/15 text-vault-accent border border-vault-accent/30"
                    : "text-slate-300 hover:bg-vault-card"
                }`}
              >
                <Icon className="w-4 h-4" />
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-4 p-3 rounded-lg bg-vault-card border border-vault-border text-[11px] text-slate-400">
          Zero permanent delete. All cleanups go through reversible Quarantine.
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 min-w-0 p-4 md:p-6 pb-20 md:pb-6">{children}</main>

      {/* Mobile Bottom Nav */}
      <nav className="md:hidden fixed bottom-0 left-0 right-0 z-30 flex justify-around bg-vault-surface border-t border-vault-border py-2">
        {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
          const active = pathname === href;
          return (
            <Link
              key={href}
              href={href}
              className={`flex flex-col items-center gap-0.5 text-[10px] px-2 ${
                active ? "text-vault-accent" : "text-slate-400"
              }`}
            >
              <Icon className="w-4 h-4" />
              <span className="truncate max-w-[60px]">{label.split(" ")[0]}</span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
