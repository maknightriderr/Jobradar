"use client";

import Link from "next/link";
import { use, useState } from "react";
import { ShieldAlert } from "lucide-react";
import { api, useApi } from "@/lib/api";
import { experience, fmtDate, human } from "@/lib/format";
import type { MatchDetail } from "@/lib/types";
import { CompanyResearch, type Research } from "@/components/CompanyResearch";
import { MatchBreakdown } from "@/components/MatchBreakdown";
import { Button, Card, ErrorNote, Notice, PageHeader, Spinner, StateBadge } from "@/components/ui";

type JobDetail = {
  id: number; title: string; company_name: string; location: string | null; work_arrangement: string; description: string;
  experience_min: number | null; experience_max: number | null; salary_text: string | null; posted_at: string | null;
  first_seen_at: string; retrieved_at: string; url: string; apply_url: string; source: string; publisher: string | null;
  is_active: boolean; injection_flags: string[]; match: MatchDetail | null;
  application: { id: number; state: string } | null; company_research: Research | null;
  career_gaps: { skill: string; classification: string; evidence: string; recommendation: string }[];
  duplicates: { id: number; url: string; reason: string }[];
};

export default function JobPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: j, error, loading, reload } = useApi<JobDetail>(`jobs/${id}`);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function act(kind: "prepare" | "rescore") {
    setBusy(kind); setErr(null); setMsg(null);
    try {
      if (kind === "prepare") {
        await api("applications/prepare", { method: "POST", json: { job_id: Number(id) } });
        setMsg("Preparation started. The package will appear in the Approval Center when ready.");
      } else {
        await api(`jobs/${id}/rescore`, { method: "POST" });
        setMsg("Re-scoring queued.");
      }
      reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  }

  if (loading && !j) return <Spinner />;
  if (!j) return <ErrorNote error={error} />;
  return (
    <>
      <PageHeader title={j.title} subtitle={<>{j.company_name} · {j.location ?? "Location not stated"} · {human(j.work_arrangement)}</>}
        actions={<>
          <a className="btn-ghost" href={j.url} target="_blank" rel="noopener noreferrer nofollow">Original listing ↗</a>
          <Button variant="ghost" busy={busy === "rescore"} onClick={() => act("rescore")}>Re-score</Button>
          {j.application ? <Link className="btn" href={`/approvals/${j.application.id}`}>Open application</Link>
            : <Button busy={busy === "prepare"} disabled={!j.match?.qualifies} title={j.match?.qualifies ? undefined : "Only jobs at or above your threshold can be prepared"} onClick={() => act("prepare")}>Prepare application</Button>}
        </>} />
      <div className="mb-4 space-y-2">
        <ErrorNote error={err} />
        {msg && <Notice tone="good">{msg}</Notice>}
        {j.injection_flags?.length > 0 && <Notice tone="warn"><ShieldAlert className="mr-1 inline h-4 w-4" />This listing contains text that tries to instruct AI systems ({j.injection_flags.join("; ")}). It was treated as untrusted data and scored by rules only.</Notice>}
        {!j.is_active && <Notice tone="warn">This job appears to be closed.</Notice>}
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {j.match ? <MatchBreakdown m={j.match} /> : <Card title="Match score"><p className="text-sm muted">Not scored yet.</p></Card>}
          <Card title="Job description"><div className="max-h-[32rem] overflow-y-auto whitespace-pre-wrap text-sm">{j.description}</div></Card>
        </div>
        <div className="space-y-4">
          <Card title="Details">
            <dl className="grid grid-cols-2 gap-1 text-sm">
              <dt className="muted">Experience</dt><dd>{experience(j.experience_min, j.experience_max)}</dd>
              <dt className="muted">Salary</dt><dd>{j.salary_text ?? "Not stated"}</dd>
              <dt className="muted">Posted</dt><dd>{fmtDate(j.posted_at)}</dd>
              <dt className="muted">Retrieved</dt><dd>{fmtDate(j.retrieved_at, true)}</dd>
              <dt className="muted">Source</dt><dd>{j.source}{j.publisher ? ` (${j.publisher})` : ""}</dd>
              <dt className="muted">Application</dt><dd>{j.application ? <StateBadge state={j.application.state} /> : "Not started"}</dd>
            </dl>
            {!!j.duplicates.length && <p className="mt-2 text-xs muted">Also listed at {j.duplicates.length} other source(s); merged as duplicates.</p>}
          </Card>
          <CompanyResearch r={j.company_research} />
          <Card title="Career gaps for this job">
            {j.career_gaps.length ? (
              <ul className="space-y-2 text-sm">{j.career_gaps.map((g, i) => (
                <li key={i}><span className="font-medium">{g.skill}</span> <span className="chip bg-slate-100 dark:bg-slate-800">{human(g.classification)}</span><p className="text-xs muted">{g.recommendation}</p></li>
              ))}</ul>
            ) : <p className="text-sm muted">No gap analysis yet.</p>}
          </Card>
        </div>
      </div>
    </>
  );
}
