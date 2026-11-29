import Link from "next/link";
import { sql } from "@/lib/db";
import { learnLinks } from "@/lib/format";

type Count = { skill: string; n: number };

export default async function InsightsPage() {
  const [summary] = await sql<{ total: number; avg: number | null; apply: number }[]>`
    select count(*)::int as total, round(avg(score))::int as avg, count(*) filter (where verdict = 'Apply')::int as apply
    from matches where created_at > now() - interval '30 days'`;

  // Gaps weighted toward jobs you're close to (score >= 50): those are the skills that unlock interviews.
  const missing = await sql<Count[]>`
    select mode() within group (order by s) as skill, count(*)::int as n
    from matches m, unnest(m.missing_skills) s
    where m.created_at > now() - interval '30 days' and m.score >= 50
    group by lower(s) order by n desc limit 15`;

  const strengths = await sql<Count[]>`
    select mode() within group (order by s) as skill, count(*)::int as n
    from matches m, unnest(m.matched_skills) s
    where m.created_at > now() - interval '30 days'
    group by lower(s) order by n desc limit 12`;

  const sources = await sql<{ source: string; jobs: number }[]>`
    select split_part(source, ':', 1) as source, count(*)::int as jobs
    from jobs where fetched_at > now() - interval '7 days'
    group by 1 order by 2 desc`;

  const maxMissing = missing[0]?.n ?? 1;
  const close = await sql<{ n: number }[]>`
    select count(*)::int as n from matches where created_at > now() - interval '30 days' and score >= 50`;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold">Skill gaps & insights</h1>
        <p className="text-sm muted">Based on jobs matched in the last 30 days.</p>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <Stat label="Jobs scored" value={summary.total} href="/?verdict=all&min=0&days=30" />
        <Stat label="Average match" value={summary.avg ?? "–"} />
        <Stat label="Recommended to apply" value={summary.apply} href="/?verdict=Apply&min=0&days=30" />
      </div>

      <section className="card space-y-3">
        <h2 className="font-semibold">Top skills to learn</h2>
        <p className="text-sm muted">
          How often each skill was missing across the {close[0].n} jobs where you scored 50 or more. Learning the top few
          gives you the biggest boost.
        </p>
        {missing.length === 0 ? (
          <p className="text-sm muted">Not enough data yet.</p>
        ) : (
          <ul className="space-y-2.5">
            {missing.map((s) => (
              <li key={s.skill} className="space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span className="font-medium">{s.skill}</span>
                  <span className="flex flex-wrap gap-2 text-xs">
                    {learnLinks(s.skill).map((l) => (
                      <a key={l.label} href={l.href} target="_blank" rel="noopener noreferrer" className="text-indigo-600 hover:underline">
                        {l.label}
                      </a>
                    ))}
                    <span className="muted">{s.n} jobs</span>
                  </span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800">
                  <div className="h-2 rounded-full bg-amber-500" style={{ width: `${(s.n / maxMissing) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="grid gap-4 md:grid-cols-2">
        <section className="card space-y-2">
          <h2 className="font-semibold">Your strongest skills (most in demand)</h2>
          <div className="flex flex-wrap gap-1.5">
            {strengths.map((s) => (
              <span key={s.skill} className="chip bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300">
                {s.skill} · {s.n}
              </span>
            ))}
            {strengths.length === 0 && <span className="text-sm muted">Not enough data yet.</span>}
          </div>
        </section>
        <section className="card space-y-2">
          <h2 className="font-semibold">Jobs fetched per source (7 days)</h2>
          <ul className="space-y-1 text-sm">
            {sources.map((s) => (
              <li key={s.source} className="flex justify-between">
                <span>{s.source}</span>
                <span className="muted">{s.jobs}</span>
              </li>
            ))}
            {sources.length === 0 && <li className="muted">No jobs fetched yet.</li>}
          </ul>
        </section>
      </div>
    </div>
  );
}

function Stat({ label, value, href }: { label: string; value: number | string; href?: string }) {
  const body = (
    <>
      <div className="text-2xl font-bold">{value}</div>
      <div className="text-sm muted">
        {label}
        {href && <span className="text-indigo-600"> · view →</span>}
      </div>
    </>
  );
  return href ? (
    <Link href={href} className="card block hover:border-indigo-400">
      {body}
    </Link>
  ) : (
    <div className="card">{body}</div>
  );
}
