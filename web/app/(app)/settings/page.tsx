"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, useApi } from "@/lib/api";
import { human } from "@/lib/format";
import { Button, Card, ErrorNote, Notice, PageHeader, Spinner, StateBadge } from "@/components/ui";

type Settings = {
  match_threshold: number; extra_scan_times: string[]; career_boards: string[]; email_notifications: boolean;
  application_defaults: Record<string, string>; application_mode: string; timezone: string;
  mandatory_scans: Record<string, string>; approval_required_for: string[];
};
type Integrations = {
  ai: { provider: string; model: string; configured: boolean }[];
  gmail: { oauth_configured: boolean; status: string; account: string | null; last_tested_at: string | null };
  linkedin: { status: string; method: string };
  job_sources: { key: string; name: string; configured: boolean; access: string }[];
};

export default function SettingsPage() {
  const { data: s, error, reload } = useApi<Settings>("settings");
  const { data: integ } = useApi<Integrations>("integrations");
  const [form, setForm] = useState<Settings | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (s) setForm(s); }, [s]);

  async function save() {
    if (!form) return;
    setBusy(true); setErr(null); setMsg(null);
    try {
      await api("settings", { method: "PUT", json: {
        match_threshold: Number(form.match_threshold), extra_scan_times: form.extra_scan_times.filter(Boolean),
        career_boards: form.career_boards.filter(Boolean), email_notifications: form.email_notifications,
        application_defaults: form.application_defaults,
      } });
      setMsg("Saved. A new threshold affects future preparation only; it never approves or submits anything.");
      reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function exportData() {
    const d = await api("privacy/export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" }));
    const a = document.createElement("a"); a.href = url; a.download = "careeros-export.json"; a.click(); URL.revokeObjectURL(url);
  }
  async function deleteData() {
    const c = prompt('This deletes your profile, resumes, applications and emails. Type "DELETE MY DATA" to confirm.');
    if (c !== "DELETE MY DATA") return;
    try { await api("privacy/delete", { method: "POST", json: { confirm: c } }); setMsg("Your career data was deleted."); } catch (e) { setErr((e as Error).message); }
  }

  if (!form) return error ? <ErrorNote error={error} /> : <Spinner />;
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setForm({ ...form, [k]: v });
  return (
    <>
      <PageHeader title="Settings & Integrations" />
      <div className="mb-3 space-y-2"><ErrorNote error={err} />{msg && <Notice tone="good">{msg}</Notice>}</div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Application mode">
          <p className="text-sm"><b>Prepare and seek my approval</b> (fixed).</p>
          <p className="mt-1 text-sm muted">Always requires your explicit approval for: {form.approval_required_for.join(", ")}. Declarations and consents need separate authorisation.</p>
        </Card>
        <Card title="Matching & scans">
          <label className="label" htmlFor="thr">Minimum match score for preparation: {form.match_threshold}%</label>
          <input id="thr" type="range" min={50} max={100} value={form.match_threshold} onChange={(e) => set("match_threshold", Number(e.target.value))} className="w-full" />
          <p className="mt-1 text-xs muted">Default 80%. Jobs below it are listed but not prepared.</p>
          <p className="mt-3 text-sm">Mandatory scans: {Object.values(form.mandatory_scans).join(" and ")} ({form.timezone})</p>
          <label className="label mt-2" htmlFor="extra">Extra scan times (HH:MM IST, comma separated, optional)</label>
          <input id="extra" className="input" value={form.extra_scan_times.join(", ")} onChange={(e) => set("extra_scan_times", e.target.value.split(",").map((x) => x.trim()))} />
          <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={form.email_notifications} onChange={(e) => set("email_notifications", e.target.checked)} /> Email me notifications (if SMTP is configured)</label>
        </Card>
        <Card title="Standard application answers" className="lg:col-span-2">
          <p className="mb-2 text-xs muted">Used to pre-fill forms. Leave blank and you will be asked per application; nothing is guessed. Salary values are only used if you enter them here.</p>
          <div className="grid gap-3 md:grid-cols-3">
            {Object.keys(form.application_defaults).map((k) => (
              <div key={k}><label className="label" htmlFor={k}>{human(k)}</label>
                <input id={k} className="input" value={form.application_defaults[k] ?? ""} onChange={(e) => set("application_defaults", { ...form.application_defaults, [k]: e.target.value })} /></div>
            ))}
          </div>
        </Card>
        <Card title="Company career boards (public APIs)">
          <p className="mb-2 text-xs muted">One per line: greenhouse:&lt;board-token&gt; or lever:&lt;company-slug&gt;.</p>
          <textarea className="input" rows={4} value={form.career_boards.join("\n")} onChange={(e) => set("career_boards", e.target.value.split("\n").map((x) => x.trim()))} />
        </Card>
        <Card title="Integrations">
          {!integ ? <Spinner /> : (
            <ul className="space-y-2 text-sm">
              {integ.ai.map((p) => <li key={p.provider} className="flex justify-between"><span>AI: {p.provider} ({p.model})</span><StateBadge state={p.configured ? "configured" : "not_configured"} /></li>)}
              <li className="flex justify-between"><Link href="/gmail" className="text-indigo-600">Gmail{integ.gmail.account ? ` (${integ.gmail.account})` : ""}</Link><StateBadge state={integ.gmail.status} /></li>
              <li className="flex justify-between"><Link href="/profile" className="text-indigo-600">LinkedIn ({integ.linkedin.method})</Link><StateBadge state={integ.linkedin.status} /></li>
              {integ.job_sources.map((j) => <li key={j.key} className="flex justify-between gap-2"><span>{j.name} <span className="text-xs muted">· {j.access}</span></span><StateBadge state={j.configured ? "configured" : "not_configured"} /></li>)}
            </ul>
          )}
          <p className="mt-2 text-xs muted">“Configured” means credentials are present. Gmail shows “connected” only after a successful authorised test call.</p>
        </Card>
        <Card title="Password">
          <form className="space-y-2" onSubmit={async (e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
            setErr(null); setMsg(null);
            try { await api("auth/change-password", { method: "POST", json: f }); setMsg("Password changed."); (e.target as HTMLFormElement).reset(); }
            catch (x) { setErr((x as Error).message); }
          }}>
            <input name="current_password" type="password" autoComplete="current-password" required placeholder="Current password" className="input" aria-label="Current password" />
            <input name="new_password" type="password" autoComplete="new-password" required minLength={12} placeholder="New password (12+ characters)" className="input" aria-label="New password" />
            <Button type="submit" variant="ghost">Change password</Button>
          </form>
        </Card>
        <Card title="Your data">
          <div className="flex flex-wrap gap-2"><Button variant="ghost" onClick={exportData}>Export my data (JSON)</Button><Button variant="danger" onClick={deleteData}>Delete my career data</Button></div>
        </Card>
      </div>
      <div className="mt-4"><Button busy={busy} onClick={save}>Save settings</Button></div>
    </>
  );
}
