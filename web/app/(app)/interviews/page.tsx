"use client";

import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { AppSummary, Page } from "@/lib/types";
import { ReportView } from "@/components/ReportView";
import { Button, Card, Empty, ErrorNote, Notice, PageHeader, Spinner, StateBadge } from "@/components/ui";

type IV = { id: number; application_id: number; job_title: string; company: string; scheduled_at: string | null; round_name: string | null; mode: string | null; location_or_link: string | null; interviewer: string | null; status: string };
type Data = { interviews: IV[]; prep_reports: { id: number; title: string; created_at: string; application_id: number | null }[] };

export default function Interviews() {
  const { data, error, loading, reload } = useApi<Data>("interviews");
  const { data: apps } = useApi<Page<AppSummary>>("applications?state=SUBMITTED,CONFIRMATION_VERIFIED,APPLICATION_TRACKED&limit=100");
  const [report, setReport] = useState<number | null>(null);
  const { data: rep } = useApi<{ title: string; content: Record<string, unknown> }>(report ? `reports/${report}` : null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function add(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    setErr(null);
    try {
      await api("interviews", { method: "POST", json: { ...f, application_id: Number(f.application_id), scheduled_at: f.scheduled_at ? new Date(f.scheduled_at).toISOString() : null } });
      (e.target as HTMLFormElement).reset(); reload();
    } catch (x) { setErr((x as Error).message); }
  }
  async function prep(appId: number, ivId?: number) {
    try { await api(`applications/${appId}/interview-prep${ivId ? `?interview_id=${ivId}` : ""}`, { method: "POST" }); setMsg("Preparation pack is being generated from your verified profile."); setTimeout(reload, 8000); }
    catch (x) { setErr((x as Error).message); }
  }

  if (loading && !data) return <Spinner />;
  return (
    <>
      <PageHeader title="Interview Preparation" subtitle="Interviews detected in Gmail or added by you, with preparation packs grounded in your real experience." />
      <div className="mb-3 space-y-2"><ErrorNote error={error ?? err} />{msg && <Notice tone="good">{msg}</Notice>}</div>
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-3 lg:col-span-2">
          {data?.interviews.length ? data.interviews.map((i) => (
            <div key={i.id} className="card flex flex-wrap items-center gap-3">
              <div><div className="font-medium">{i.job_title} · {i.company}</div>
                <div className="text-sm muted">{i.round_name ?? "Interview"} · {fmtDate(i.scheduled_at, true)} · {i.mode ?? "mode tbc"} {i.interviewer ? `· ${i.interviewer}` : ""}</div></div>
              <StateBadge state={i.status} />
              <Button variant="ghost" onClick={() => prep(i.application_id, i.id)}>Generate prep pack</Button>
            </div>
          )) : <Empty>No interviews yet.</Empty>}
          {report && rep && <Card title={rep.title} actions={<button className="text-sm text-indigo-600" onClick={() => setReport(null)}>Close</button>}><ReportView content={rep.content} /></Card>}
        </div>
        <div className="space-y-4">
          <Card title="Add an interview">
            <form onSubmit={add} className="space-y-2">
              <select name="application_id" required className="input" aria-label="Application">
                <option value="">Application…</option>
                {apps?.items.map((a) => <option key={a.id} value={a.id}>{a.job.title} · {a.job.company}</option>)}
              </select>
              <input name="scheduled_at" type="datetime-local" className="input" aria-label="Date and time" />
              <input name="round_name" placeholder="Round (e.g. Hiring manager)" className="input" />
              <input name="mode" placeholder="Mode (video, onsite…)" className="input" />
              <input name="location_or_link" placeholder="Location or meeting link" className="input" />
              <input name="interviewer" placeholder="Interviewer" className="input" />
              <Button type="submit">Add</Button>
            </form>
          </Card>
          <Card title="Preparation packs">
            <ul className="space-y-1 text-sm">{data?.prep_reports.map((r) => <li key={r.id}><button className="text-left text-indigo-600" onClick={() => setReport(r.id)}>{r.title}</button> <span className="text-xs muted">{fmtDate(r.created_at)}</span></li>)}</ul>
            {!data?.prep_reports.length && <p className="text-sm muted">None yet.</p>}
          </Card>
        </div>
      </div>
    </>
  );
}
