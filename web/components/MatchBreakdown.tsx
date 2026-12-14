"use client";

import type { MatchDetail } from "@/lib/types";
import { Card, List, ScoreBadge } from "./ui";

export function MatchBreakdown({ m }: { m: MatchDetail }) {
  const cats = Object.entries(m.category_scores ?? {});
  return (
    <Card title={<span className="flex items-center gap-2">Match score <ScoreBadge score={Number(m.overall_score)} /> <span className="text-xs font-normal muted">{m.classification} · threshold {m.threshold}% · {m.method === "hybrid" ? "rules + AI" : "rules only"}</span></span>}>
      <div className="space-y-2">
        {cats.map(([k, c]) => (
          <details key={k} className="rounded-lg border border-slate-200 p-2 dark:border-slate-800">
            <summary className="flex cursor-pointer items-center gap-3 text-sm">
              <span className="w-56 shrink-0">{c.label} <span className="muted">({c.weight}%)</span></span>
              <span className="h-2 flex-1 overflow-hidden rounded bg-slate-100 dark:bg-slate-800" aria-hidden>
                <span className="block h-2 bg-indigo-500" style={{ width: `${c.score}%` }} />
              </span>
              <span className="w-24 text-right tabular-nums">{c.score.toFixed(0)} → {c.weighted.toFixed(1)}</span>
            </summary>
            <div className="mt-2 grid gap-2 text-sm md:grid-cols-2">
              <div><div className="text-xs font-medium muted">Evidence</div><List items={c.evidence} /></div>
              <div><div className="text-xs font-medium muted">Gaps</div><List items={c.gaps} /></div>
              <div className="text-xs muted md:col-span-2">Rule score {c.rule_score}{c.llm_score != null ? ` · AI score ${c.llm_score}` : ""}</div>
            </div>
          </details>
        ))}
      </div>
      <p className="mt-3 text-sm">{m.explanation}</p>
      <p className="mt-1 text-sm font-medium">{m.recommendation}</p>
      <div className="mt-3 grid gap-3 text-sm md:grid-cols-2">
        <div><div className="text-xs font-medium muted">Mandatory gaps</div><List items={m.mandatory_gaps} /></div>
        <div><div className="text-xs font-medium muted">Preferred gaps</div><List items={m.preferred_gaps} /></div>
        <div><div className="text-xs font-medium muted">Relevant skills</div><List items={m.relevant_skills} /></div>
        <div><div className="text-xs font-medium muted">Matching experience</div><List items={m.matching_experience} /></div>
      </div>
    </Card>
  );
}
