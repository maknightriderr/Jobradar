"use client";

import { useState } from "react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, useApi } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { Button, Card, Empty, ErrorNote, List, Notice, PageHeader, Spinner, Stat } from "@/components/ui";

type Overview = {
  has_resume: boolean; version_no?: number; overall?: number; keyword_coverage?: number | null; jobs_analysed?: number;
  ats?: { score: number; issues: string[]; bullets: number; quantified_bullets: number; action_bullets?: number; words?: number };
  keywords_present?: string[]; keywords_missing?: string[];
  role_alignment?: Record<string, { score: number; present: string[]; missing: string[] }>;
  market_trends?: { term: string; jobs: number }[]; disclaimer?: string;
  recommendation_counts: Record<string, number>;
  version_history: { id: number; version_no: number; change_summary: string | null; created_at: string; created_by: string }[];
};
type Rec = {
  id: number; section: string; existing_text: string | null; recommended_text: string | null; reason: string;
  market_requirement: string | null; supporting_job_count: number; expected_benefit: string | null; priority: string;
  confidence: string; evidence: string | null; status: string; question_for_user: string | null;
};

function RecCard({ r, onDone }: { r: Rec; onDone: () => void }) {
  const [mode, setMode] = useState<"view" | "edit" | "answer">(r.status === "needs_user_input" ? "answer" : "view");
  const [text, setText] = useState(r.recommended_text ?? "");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function decide(decision: string, extra: Record<string, string> = {}) {
    setBusy(decision); setErr(null);
    try { await api(`resume-recommendations/${r.id}/decide`, { method: "POST", json: { decision, ...extra } }); onDone(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  }
  return (
    <div className="card space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{r.section}</span>
        <span className="chip bg-slate-100 dark:bg-slate-800">Priority {r.priority}</span>
        <span className="chip bg-slate-100 dark:bg-slate-800">Confidence {r.confidence}</span>
        <span className="text-xs muted">Supported by {r.supporting_job_count} job(s)</span>
      </div>
      <p className="text-sm">{r.reason}</p>
      {r.market_requirement && <p className="text-xs muted">Market: {r.market_requirement}</p>}
      {r.evidence && <p className="text-xs muted">Evidence: {r.evidence}</p>}
      {r.status === "needs_user_input" ? (
        <>
          <Notice tone="warn">{r.question_for_user}</Notice>
          <textarea className="input" rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="Describe your real experience (facts only), or reject this suggestion." />
          <div className="flex gap-2">
            <Button busy={busy === "answer"} disabled={!text.trim()} onClick={() => decide("answer", { response: text })}>Submit answer</Button>
            <Button variant="ghost" busy={busy === "reject"} onClick={() => decide("reject")}>I don&apos;t have this — reject</Button>
          </div>
        </>
      ) : (
        <>
          <div className="grid gap-2 md:grid-cols-2">
            <div><div className="text-xs font-medium muted">Current</div><div className="prose-doc text-xs">{r.existing_text || "(nothing)"}</div></div>
            <div><div className="text-xs font-medium muted">Recommended</div>
              {mode === "edit" ? <textarea className="input text-xs" rows={4} value={text} onChange={(e) => setText(e.target.value)} /> : <div className="prose-doc text-xs">{r.recommended_text}</div>}
            </div>
          </div>
          {r.expected_benefit && <p className="text-xs muted">Benefit: {r.expected_benefit}</p>}
          <div className="flex flex-wrap gap-2">
            {mode === "edit"
              ? <Button busy={busy === "edit"} disabled={!text.trim()} onClick={() => decide("edit", { edited_text: text })}>Apply my edit (new master version)</Button>
              : <Button busy={busy === "approve"} onClick={() => decide("approve")}>Approve (new master version)</Button>}
            <Button variant="ghost" onClick={() => setMode(mode === "edit" ? "view" : "edit")}>{mode === "edit" ? "Cancel edit" : "Edit"}</Button>
            <Button variant="ghost" busy={busy === "reject"} onClick={() => decide("reject")}>Reject</Button>
          </div>
        </>
      )}
      <ErrorNote error={err} />
    </div>
  );
}

export default function ResumeIntelligence() {
  const { data, error, loading, reload } = useApi<Overview>("resume-intelligence");
  const { data: recs, reload: reloadRecs } = useApi<Rec[]>("resume-recommendations");
  const [msg, setMsg] = useState<string | null>(null);
  async function analyze() {
    try { await api("resume-intelligence/analyze", { method: "POST" }); setMsg("Analysis queued; refresh in a minute."); } catch (e) { setMsg((e as Error).message); }
  }
  if (loading && !data) return <Spinner />;
  if (!data) return <ErrorNote error={error} />;
  if (!data.has_resume) return <><PageHeader title="Resume Intelligence Center" /><Empty>Upload your resume in the Resume &amp; Cover Letter Studio to start.</Empty></>;
  const roles = Object.entries(data.role_alignment ?? {}).map(([role, r]) => ({ role, score: r.score }));
  return (
    <>
      <PageHeader title="Resume Intelligence Center" subtitle={`Approved master v${data.version_no} analysed against ${data.jobs_analysed} relevant jobs from the last 30 days.`}
        actions={<Button variant="ghost" onClick={analyze}>Re-analyse</Button>} />
      {msg && <div className="mb-3"><Notice>{msg}</Notice></div>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Overall" value={`${data.overall}%`} />
        <Stat label="ATS structure" value={`${data.ats?.score}%`} />
        <Stat label="Keyword coverage" value={data.keyword_coverage != null ? `${data.keyword_coverage}%` : "—"} hint="vs. recent job descriptions" />
        <Stat label="Pending decisions" value={(data.recommendation_counts.pending ?? 0) + (data.recommendation_counts.needs_user_input ?? 0)} />
      </div>
      <p className="mt-2 text-xs muted">{data.disclaimer}</p>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Role alignment">
          <div className="h-56"><ResponsiveContainer><BarChart data={roles} layout="vertical" margin={{ left: 20 }}>
            <XAxis type="number" domain={[0, 100]} fontSize={12} /><YAxis type="category" dataKey="role" width={130} fontSize={11} /><Tooltip /><Bar dataKey="score" fill="#4f46e5" name="Alignment %" />
          </BarChart></ResponsiveContainer></div>
        </Card>
        <Card title="Market keywords">
          <div className="text-xs font-medium muted">Present</div>
          <div className="mb-2 flex flex-wrap gap-1">{data.keywords_present?.map((k) => <span key={k} className="chip bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">{k}</span>)}</div>
          <div className="text-xs font-medium muted">Not in your resume</div>
          <div className="flex flex-wrap gap-1">{data.keywords_missing?.map((k) => <span key={k} className="chip bg-slate-100 dark:bg-slate-800">{k}</span>)}</div>
          <p className="mt-2 text-xs muted">Missing keywords are only suggested where your verified profile shows real evidence.</p>
        </Card>
        <Card title="ATS findings"><List items={data.ats?.issues} empty="No structural issues found." />
          <p className="mt-2 text-xs muted">{data.ats?.quantified_bullets} of {data.ats?.bullets} bullets show measurable results.</p></Card>
      </div>

      <h2 className="mb-2 mt-6 text-sm font-semibold">Recommendations awaiting your decision</h2>
      <Notice>Approving creates a new approved-master version; your original upload and earlier versions are never overwritten. A suggestion needs support from several relevant jobs, never one unusual vacancy.</Notice>
      <div className="mt-3 space-y-3">
        {recs?.map((r) => <RecCard key={r.id} r={r} onDone={() => { reloadRecs(); reload(); }} />)}
        {!recs?.length && <Empty>No open recommendations.</Empty>}
      </div>

      <Card title="Master resume version history" className="mt-6">
        <ul className="space-y-1 text-sm">{data.version_history.map((v) => (
          <li key={v.id}>v{v.version_no} · {fmtDate(v.created_at, true)} · <span className="muted">{v.created_by}</span> — {v.change_summary}</li>
        ))}</ul>
      </Card>
    </>
  );
}
