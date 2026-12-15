"use client";

import { useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import { ErrorNote, Spinner, Table } from "./ui";

type Skipped = {
  scan: { id: number; slot: string; status: string; started_at: string; jobs_discovered: number; jobs_new: number; jobs_duplicate: number; jobs_qualified: number } | null;
  sources: { source: string; status: string; fetched: number; errors: string[]; skipped: number }[];
  counts: Record<string, number>;
  items: { source: string; title: string; company: string; location: string; url: string | null; category: string; reason: string }[];
  labels: Record<string, string>;
};

/** What the latest scan fetched, what it skipped and why — so it is clear why few relevant jobs arrived. */
export function SkippedJobs() {
  const { data, error, loading } = useApi<Skipped>("jobs/skipped");
  if (loading && !data) return <Spinner />;
  if (!data) return <ErrorNote error={error} />;
  if (!data.scan) return <p className="text-sm muted">No finished scan yet.</p>;
  const s = data.scan;
  return (
    <div className="space-y-3">
      <p className="text-sm">
        Scan #{s.id} ({human(s.slot)}, {fmtDate(s.started_at, true)}): fetched <b>{s.jobs_discovered}</b>, new <b>{s.jobs_new}</b>,
        already known <b>{s.jobs_duplicate}</b>, qualified for approval <b>{s.jobs_qualified}</b>.
      </p>
      <ul className="space-y-1 text-sm">
        {data.sources.map((x) => (
          <li key={x.source}>
            <span className="font-medium">{x.source}</span>: {human(x.status ?? "")} · fetched {x.fetched} · skipped {x.skipped}
            {x.errors.map((e, i) => <div key={i} className="text-xs text-rose-600">{e}</div>)}
          </li>
        ))}
      </ul>
      {Object.keys(data.counts).length > 0 && (
        <div className="flex flex-wrap gap-2">
          {Object.entries(data.counts).map(([k, n]) => <span key={k} className="chip bg-slate-100 dark:bg-slate-800">{data.labels[k] ?? human(k)}: {n}</span>)}
        </div>
      )}
      <Table head={["Job title", "Company", "Location", "Source", "Why skipped"]} empty={!data.items.length}>
        {data.items.map((j, i) => (
          <tr key={i} className="align-top">
            <td className="px-3 py-2">{j.url ? <a href={j.url} target="_blank" rel="noopener noreferrer nofollow" className="hover:underline">{j.title} ↗</a> : j.title}</td>
            <td className="px-3 py-2">{j.company}</td>
            <td className="px-3 py-2">{j.location || "—"}</td>
            <td className="px-3 py-2 text-xs">{j.source}</td>
            <td className="px-3 py-2 text-sm">{j.reason}</td>
          </tr>
        ))}
      </Table>
      <p className="text-xs muted">If a skipped job is actually right for you, add it with &quot;Import a job&quot;; imported jobs are never filtered.</p>
    </div>
  );
}
