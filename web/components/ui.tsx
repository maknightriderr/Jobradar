"use client";

import Link from "next/link";
import { Loader2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { human } from "@/lib/format";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, children, className, actions }: { title?: ReactNode; children: ReactNode; className?: string; actions?: ReactNode }) {
  return (
    <section className={cx("card", className)}>
      {(title || actions) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h2 className="text-sm font-semibold">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint, href, tone }: { label: string; value: ReactNode; hint?: string; href?: string; tone?: "good" | "warn" | "bad" }) {
  const body = (
    <div className="card h-full transition hover:border-indigo-400">
      <div className="text-xs font-medium uppercase tracking-wide muted">{label}</div>
      <div className={cx("mt-1 text-2xl font-semibold", tone === "good" && "text-emerald-600", tone === "warn" && "text-amber-600", tone === "bad" && "text-rose-600")}>{value}</div>
      {hint && <div className="mt-1 text-xs muted">{hint}</div>}
    </div>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-8 text-sm muted">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {label}…
    </div>
  );
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 p-3 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-200">{error}</div>;
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warn" | "good" }) {
  const t = {
    info: "border-indigo-200 bg-indigo-50 text-indigo-900 dark:border-indigo-900 dark:bg-indigo-950/40 dark:text-indigo-200",
    warn: "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
    good: "border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200",
  }[tone];
  return <div className={cx("rounded-lg border p-3 text-sm", t)}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-slate-300 p-8 text-center text-sm muted dark:border-slate-700">{children}</div>;
}

export function ScoreBadge({ score }: { score: number | null | undefined }) {
  if (score == null) return <span className="chip bg-slate-100 text-slate-500 dark:bg-slate-800">not scored</span>;
  const tone =
    score >= 90 ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
    : score >= 80 ? "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300"
    : score >= 70 ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
    : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300";
  return <span className={cx("chip tabular-nums", tone)}>{score.toFixed(score % 1 ? 1 : 0)}%</span>;
}

const STATE_TONE: Record<string, string> = {
  PENDING_USER_APPROVAL: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  APPROVED: "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300",
  SUBMITTED: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  CONFIRMATION_VERIFIED: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  APPLICATION_TRACKED: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  QA_FAILED: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
  SUBMISSION_FAILED: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
  REJECTED: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  failed: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
  succeeded: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  running: "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300",
  queued: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  retrying: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  partial: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  error: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
  idle: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
};

export function StateBadge({ state }: { state?: string | null }) {
  if (!state) return <span className="muted">—</span>;
  return <span className={cx("chip whitespace-nowrap", STATE_TONE[state] ?? "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300")}>{human(state)}</span>;
}

export function Table({ head, children, empty }: { head: ReactNode[]; children: ReactNode; empty?: boolean }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
      <table className="w-full min-w-[720px] text-left text-sm">
        <thead className="bg-slate-50 text-xs uppercase tracking-wide muted dark:bg-slate-900">
          <tr>{head.map((h, i) => <th key={i} scope="col" className="px-3 py-2 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-950">{children}</tbody>
      </table>
      {empty && <div className="p-6 text-center text-sm muted">Nothing here yet.</div>}
    </div>
  );
}

export function Button({ children, onClick, busy, variant = "primary", type = "button", disabled, title }: {
  children: ReactNode; onClick?: () => unknown; busy?: boolean; variant?: "primary" | "ghost" | "danger"; type?: "button" | "submit"; disabled?: boolean; title?: string;
}) {
  // Every button shows a spinner and ignores further clicks while its action runs, so a slow request
  // never looks like a missed click and can never be fired twice.
  const [running, setRunning] = useState(false);
  const cls = variant === "primary" ? "btn" : variant === "danger" ? "btn bg-rose-600 hover:bg-rose-700" : "btn-ghost";
  const active = busy || running;
  const handle = onClick && (async () => {
    if (running) return;
    const r = onClick();
    if (r && typeof (r as Promise<unknown>).then === "function") {
      setRunning(true);
      try { await r; } finally { setRunning(false); }
    }
  });
  return (
    <button type={type} className={cls} onClick={handle} disabled={active || disabled} aria-busy={active || undefined} title={title}>
      {active && <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

export function List({ items, empty = "None" }: { items?: (string | null | undefined)[]; empty?: string }) {
  const xs = (items ?? []).filter(Boolean) as string[];
  if (!xs.length) return <p className="text-sm muted">{empty}</p>;
  return <ul className="list-disc space-y-1 pl-5 text-sm">{xs.map((x, i) => <li key={i}>{x}</li>)}</ul>;
}
