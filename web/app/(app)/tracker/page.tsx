"use client";

import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { AppSummary, Page } from "@/lib/types";
import { ErrorNote, PageHeader, ScoreBadge, Spinner, StateBadge, Table } from "@/components/ui";

const TRACKING = ["Applied", "Screening", "Interview", "Offer", "Accepted", "Rejected", "Withdrawn"];

export default function Tracker() {
  const [view, setView] = useState<"submitted" | "all">("submitted");
  const states = view === "submitted" ? "SUBMITTED,CONFIRMATION_VERIFIED,APPLICATION_TRACKED" : "";
  const { data, error, loading, reload } = useApi<Page<AppSummary>>(`applications?limit=200${states ? `&state=${states}` : ""}`);
  const [err, setErr] = useState<string | null>(null);
  async function track(id: number, tracking_status: string) {
    setErr(null);
    try { await api(`applications/${id}/tracking`, { method: "PUT", json: { tracking_status } }); reload(); } catch (e) { setErr((e as Error).message); }
  }
  const counts = TRACKING.map((t) => ({ t, n: data?.items.filter((a) => a.tracking_status === t).length ?? 0 }));
  return (
    <>
      <PageHeader title="Application Tracker" subtitle="Progress of every application after you submit it."
        actions={<select className="input" value={view} onChange={(e) => setView(e.target.value as "submitted" | "all")} aria-label="View">
          <option value="submitted">Submitted applications</option><option value="all">All applications</option></select>} />
      <div className="mb-4 flex flex-wrap gap-2">{counts.map(({ t, n }) => <span key={t} className="chip bg-slate-100 dark:bg-slate-800">{t}: {n}</span>)}</div>
      <ErrorNote error={error ?? err} />
      {loading && !data ? <Spinner /> : (
        <Table head={["Job", "Company", "Match", "Workflow state", "Submitted", "Progress", ""]} empty={!data?.items.length}>
          {data?.items.map((a) => (
            <tr key={a.id}>
              <td className="px-3 py-2 font-medium">{a.job.title}</td><td className="px-3 py-2">{a.job.company}</td>
              <td className="px-3 py-2"><ScoreBadge score={a.score} /></td><td className="px-3 py-2"><StateBadge state={a.state} /></td>
              <td className="px-3 py-2">{fmtDate(a.submitted_at)}</td>
              <td className="px-3 py-2">
                {a.submitted_at ? (
                  <select aria-label={`Progress for ${a.job.title}`} className="input py-1" value={a.tracking_status ?? "Applied"} onChange={(e) => track(a.id, e.target.value)}>
                    {TRACKING.map((t) => <option key={t}>{t}</option>)}
                  </select>
                ) : <span className="text-xs muted">not submitted</span>}
              </td>
              <td className="px-3 py-2"><Link className="text-indigo-600" href={`/approvals/${a.id}`}>Open</Link></td>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}
