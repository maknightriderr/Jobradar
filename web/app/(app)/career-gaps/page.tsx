"use client";

import { useApi } from "@/lib/api";
import { human } from "@/lib/format";
import { Card, Empty, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Gaps = { by_classification: Record<string, { skill: string; jobs: number; recommendation: string | null }[]>; resources: Record<string, { title: string; url: string }[]> };
const ORDER = ["missing_qualification", "needs_improvement", "transferable", "demonstrated"];
const BLURB: Record<string, string> = {
  missing_qualification: "Asked for, and not in your verified profile.",
  needs_improvement: "Partly evidenced; worth strengthening.",
  transferable: "Covered by related experience you can explain.",
  demonstrated: "Clearly shown in your verified profile.",
};

export default function CareerGaps() {
  const { data, error, loading } = useApi<Gaps>("career-gaps");
  if (loading && !data) return <Spinner />;
  const keys = ORDER.filter((k) => data?.by_classification[k]?.length);
  return (
    <>
      <PageHeader title="Career Gap Analysis" subtitle="Aggregated across jobs you were matched with. Counts show how many jobs raised each skill." />
      <ErrorNote error={error} />
      {!keys.length ? <Empty>No gap analysis yet. It runs for jobs that enter preparation.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-2">
          {keys.map((k) => (
            <Card key={k} title={`${human(k)} (${data!.by_classification[k].length})`}>
              <p className="mb-2 text-xs muted">{BLURB[k]}</p>
              <ul className="space-y-2 text-sm">
                {data!.by_classification[k].map((g) => (
                  <li key={g.skill}>
                    <span className="font-medium">{g.skill}</span> <span className="text-xs muted">· {g.jobs} job(s)</span>
                    {g.recommendation && <p className="text-xs muted">{g.recommendation}</p>}
                    {data!.resources[g.skill]?.map((r) => <a key={r.url} href={r.url} target="_blank" rel="noopener noreferrer" className="mr-2 text-xs text-indigo-600">{r.title} ↗</a>)}
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
