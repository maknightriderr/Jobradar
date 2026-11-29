import Link from "next/link";
import type { MatchRow } from "@/lib/db";
import { scoreColor, sourceLabel, timeAgo } from "@/lib/format";
import { StatusSelect } from "./StatusSelect";

export function ScoreBadge({ score, large = false }: { score: number; large?: boolean }) {
  return (
    <span
      className={`${scoreColor(score)} inline-flex shrink-0 items-center justify-center rounded-lg font-bold ${
        large ? "h-14 w-14 text-xl" : "h-11 w-11 text-base"
      }`}
    >
      {score}
    </span>
  );
}

const VERDICT_STYLE = {
  Apply: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300",
  Maybe: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
  Skip: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
};

export function VerdictChip({ verdict }: { verdict: MatchRow["verdict"] }) {
  return <span className={`chip ${VERDICT_STYLE[verdict]}`}>{verdict}</span>;
}

export function MatchCard({ m }: { m: MatchRow }) {
  return (
    <article className="card flex gap-4">
      <ScoreBadge score={m.score} />
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Link href={`/jobs/${m.job_id}`} className="font-semibold hover:text-indigo-600">
            {m.title}
          </Link>
          <VerdictChip verdict={m.verdict} />
          {m.is_remote && <span className="chip bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-300">Remote</span>}
        </div>
        <p className="text-sm muted">
          {[m.company, m.location, m.salary, sourceLabel(m.source), timeAgo(m.posted_at ?? m.fetched_at)]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {m.why_fit && <p className="text-sm">{m.why_fit}</p>}
        {m.missing_skills.length > 0 && (
          <p className="text-xs text-amber-700 dark:text-amber-400">Gaps: {m.missing_skills.slice(0, 6).join(", ")}</p>
        )}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <a href={m.url} target="_blank" rel="noopener noreferrer" className="btn px-3 py-1.5">
            Apply ↗
          </a>
          <Link href={`/jobs/${m.job_id}`} className="btn-ghost">
            Details & tips
          </Link>
          <StatusSelect jobId={m.job_id} status={m.status} />
        </div>
      </div>
    </article>
  );
}
