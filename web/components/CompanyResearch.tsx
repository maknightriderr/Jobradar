"use client";

import { fmtDate, human } from "@/lib/format";
import { Card } from "./ui";

export type Research = {
  summary: string | null;
  overall_confidence: string;
  created_at: string;
  findings: { topic: string; claim: string; kind: string; confidence: string; source?: string | null; source_url?: string | null }[];
  sources: { name?: string; url: string }[];
};

export function CompanyResearch({ r }: { r: Research | null }) {
  if (!r) return <Card title="Company intelligence"><p className="text-sm muted">Not researched yet. Research runs when an application is prepared.</p></Card>;
  return (
    <Card title={`Company intelligence · ${r.overall_confidence} confidence`}>
      {r.summary && <p className="mb-3 text-sm">{r.summary}</p>}
      <ul className="space-y-2 text-sm">
        {r.findings.map((f, i) => (
          <li key={i}>
            <span className="chip mr-2 bg-slate-100 dark:bg-slate-800">{human(f.topic)}</span>
            {f.claim} <span className="text-xs muted">({f.kind}, {f.confidence}{f.source_url ? "" : ", no source"})</span>
            {f.source_url && <a className="ml-1 text-xs text-indigo-600" href={f.source_url} target="_blank" rel="noopener noreferrer nofollow">source ↗</a>}
          </li>
        ))}
      </ul>
      {!!r.sources?.length && (
        <div className="mt-3 text-xs muted">Sources: {r.sources.map((s, i) => <a key={i} href={s.url} className="mr-2 underline" target="_blank" rel="noopener noreferrer nofollow">{s.name || s.url}</a>)}</div>
      )}
      <p className="mt-2 text-xs muted">Researched {fmtDate(r.created_at)}. Facts without a source are marked; treat estimates as estimates.</p>
    </Card>
  );
}
