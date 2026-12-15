"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  BarChart3, Bell, Bot, Briefcase, Building2, CheckSquare, FileText, PenLine, GraduationCap, LayoutDashboard, LogOut,
  Mail, Menu, Moon, Settings, Sparkles, Star, Sun, Target, User, X,
} from "lucide-react";
import { api, useApi } from "@/lib/api";
import { ago } from "@/lib/format";
import { cx } from "./ui";

const NAV = [
  { href: "/", label: "Executive Dashboard", icon: LayoutDashboard },
  { href: "/jobs", label: "Job Discovery", icon: Briefcase },
  { href: "/recommended", label: "Recommended Jobs", icon: Star },
  { href: "/agents", label: "Agent Command Center", icon: Bot },
  { href: "/approvals", label: "Application Approval Center", icon: CheckSquare },
  { href: "/resume-intelligence", label: "Resume Intelligence", icon: Sparkles },
  { href: "/resume-builder", label: "Resume Builder", icon: PenLine },
  { href: "/studio", label: "Resume & Cover Letter Studio", icon: FileText },
  { href: "/companies", label: "Company Intelligence", icon: Building2 },
  { href: "/career-gaps", label: "Career Gap Analysis", icon: Target },
  { href: "/interviews", label: "Interview Preparation", icon: GraduationCap },
  { href: "/tracker", label: "Application Tracker", icon: BarChart3 },
  { href: "/gmail", label: "Gmail Intelligence", icon: Mail },
  { href: "/reports", label: "Reports & Analytics", icon: BarChart3 },
  { href: "/settings", label: "Settings & Integrations", icon: Settings },
];

type Notif = { id: number; title: string; body: string | null; link: string | null; created_at: string; read_at: string | null; severity: string };

function Notifications() {
  const { data, reload } = useApi<{ items: Notif[]; unread: number }>("notifications?limit=20", { refreshMs: 30000 });
  const [open, setOpen] = useState(false);
  async function markAll() {
    await api("notifications/read", { method: "POST", json: [] }).catch(() => null);
    reload();
  }
  return (
    <div className="relative">
      <button className="btn-ghost relative" aria-label={`Notifications (${data?.unread ?? 0} unread)`} onClick={() => setOpen(!open)}>
        <Bell className="h-4 w-4" />
        {!!data?.unread && <span className="absolute -right-1 -top-1 rounded-full bg-rose-600 px-1.5 text-[10px] text-white">{data.unread}</span>}
      </button>
      {open && (
        <div className="absolute right-0 z-30 mt-2 w-80 rounded-xl border border-slate-200 bg-white p-2 shadow-lg dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between px-2 py-1">
            <span className="text-sm font-semibold">Notifications</span>
            <button className="text-xs text-indigo-600" onClick={markAll}>Mark all read</button>
          </div>
          <ul className="max-h-96 overflow-y-auto">
            {(data?.items ?? []).map((n) => (
              <li key={n.id} className={cx("rounded-lg px-2 py-2 text-sm", !n.read_at && "bg-indigo-50 dark:bg-indigo-950/40")}>
                {n.link ? <Link href={n.link} onClick={() => setOpen(false)} className="font-medium hover:underline">{n.title}</Link> : <span className="font-medium">{n.title}</span>}
                {n.body && <p className="text-xs muted">{n.body}</p>}
                <p className="text-[11px] muted">{ago(n.created_at)}</p>
              </li>
            ))}
            {!data?.items?.length && <li className="px-2 py-4 text-sm muted">No notifications.</li>}
          </ul>
        </div>
      )}
    </div>
  );
}

function ThemeToggle() {
  const [dark, setDark] = useState(false);
  useEffect(() => setDark(document.documentElement.classList.contains("dark")), []);
  function toggle() {
    const next = !dark;
    document.documentElement.classList.toggle("dark", next);
    localStorage.setItem("theme", next ? "dark" : "light");
    setDark(next);
  }
  return (
    <button className="btn-ghost" onClick={toggle} aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}>
      {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </button>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [menu, setMenu] = useState(false);
  useEffect(() => setMenu(false), [path]);
  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    window.location.href = "/login";
  }
  const active = (href: string) => (href === "/" ? path === "/" : path.startsWith(href));
  const nav = (
    <nav aria-label="Main" className="space-y-0.5">
      {NAV.map(({ href, label, icon: Icon }) => (
        <Link key={href} href={href} aria-current={active(href) ? "page" : undefined}
          className={cx("flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm", active(href) ? "bg-indigo-50 font-medium text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300" : "hover:bg-slate-100 dark:hover:bg-slate-800")}>
          <Icon className="h-4 w-4 shrink-0" aria-hidden />
          <span className="truncate">{label}</span>
        </Link>
      ))}
    </nav>
  );
  return (
    <div className="min-h-screen lg:flex">
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-950 lg:block">
        <div className="sticky top-3">
          <Link href="/" className="mb-4 block px-3 text-lg font-bold text-indigo-600">CareerOS</Link>
          {nav}
        </div>
      </aside>
      {menu && (
        <div className="fixed inset-0 z-40 bg-black/40 lg:hidden" onClick={() => setMenu(false)}>
          <aside className="h-full w-72 overflow-y-auto bg-white p-3 dark:bg-slate-950" onClick={(e) => e.stopPropagation()}>
            <button className="btn-ghost mb-3" onClick={() => setMenu(false)} aria-label="Close menu"><X className="h-4 w-4" /></button>
            {nav}
          </aside>
        </div>
      )}
      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex items-center gap-2 border-b border-slate-200 bg-white/80 px-4 py-2 backdrop-blur dark:border-slate-800 dark:bg-slate-950/80">
          <button className="btn-ghost lg:hidden" onClick={() => setMenu(true)} aria-label="Open menu"><Menu className="h-4 w-4" /></button>
          <span className="hidden text-xs muted sm:inline">Mode: prepare &amp; seek approval — nothing is submitted without you</span>
          <div className="ml-auto flex items-center gap-2">
            <Notifications />
            <ThemeToggle />
            <Link href="/profile" className="btn-ghost" aria-label="Profile"><User className="h-4 w-4" /></Link>
            <button className="btn-ghost" onClick={logout} aria-label="Log out"><LogOut className="h-4 w-4" /></button>
          </div>
        </header>
        <main className="mx-auto max-w-7xl px-4 py-6">{children}</main>
      </div>
    </div>
  );
}
