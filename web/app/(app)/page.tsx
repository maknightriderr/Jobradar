import Link from "next/link";
import { getProfile, sql, type MatchRow } from "@/lib/db";
import { MatchCard } from "@/components/MatchCard";

type Search = Promise<{ verdict?: string; min?: string; days?: string; q?: string; tracked?: string }>;

const DAYS = [1, 3, 7, 30];

export default async function MatchesPage({ searchParams }: { searchParams: Search }) {
  const sp = await searchParams;
  const profile = await getProfile();
  const verdict = ["Apply", "Maybe", "Skip", "all"].includes(sp.verdict ?? "") ? sp.verdict! : "notskip";
  const min = Math.max(0, Math.min(100, Number(sp.min ?? profile.min_score) || 0));
  const days = DAYS.includes(Number(sp.days)) ? Number(sp.days) : 7;
  const q = (sp.q ?? "").trim().slice(0, 100);
  const showTracked = sp.tracked === "1";

  const matches = await sql<MatchRow[]>`
    select m.*, j.title, j.company, j.location, j.is_remote, j.url, j.source, j.salary, j.posted_at, j.fetched_at,
           a.status
    from matches m
    join jobs j on j.id = m.job_id
    left join applications a on a.job_id = m.job_id
    where m.created_at >= now() - make_interval(days => ${days})
      and m.score >= ${min}
      ${verdict === "notskip" ? sql`and m.verdict <> 'Skip'` : verdict === "all" ? sql`` : sql`and m.verdict = ${verdict}`}
      ${q ? sql`and (j.title ilike ${"%" + q + "%"} or j.company ilike ${"%" + q + "%"})` : sql``}
      ${showTracked ? sql`` : sql`and a.status is null`}
    order by m.score desc, coalesce(j.posted_at, j.fetched_at) desc
    limit 100`;

  const [{ recent }] = matches.length
    ? [{ recent: 0 }]
    : await sql<{ recent: number }[]>`select count(*)::int as recent from matches where created_at >= now() - interval '30 days'`;

  const [stats] = await sql<{ jobs_24h: number; last_fetch: Date | null }[]>`
    select count(*) filter (where fetched_at > now() - interval '24 hours')::int as jobs_24h, max(fetched_at) as last_fetch
    from jobs`;

  return (
    <div className="space-y-5">
      {!profile.resume_text && (
        <div className="card border-indigo-300 bg-indigo-50 dark:border-indigo-800 dark:bg-indigo-950/40">
          <b>Start here:</b> upload your resume in{" "}
          <Link href="/settings" className="text-indigo-600 underline">
            Resume & settings
          </Link>
          . Jobs are matched against it on every run (every 6 hours).
        </div>
      )}

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Matches</h1>
          <p className="text-sm muted">
            {matches.length} shown · {stats.jobs_24h} jobs fetched in last 24h
            {stats.last_fetch && ` · last run ${new Date(stats.last_fetch).toLocaleString("en-IN")}`}
          </p>
        </div>
        <form className="flex flex-wrap items-end gap-2 text-sm">
          <input name="q" defaultValue={q} placeholder="Search title/company" className="input w-44" />
          <select name="verdict" defaultValue={verdict} className="input w-auto">
            <option value="notskip">Apply + Maybe</option>
            <option value="Apply">Apply only</option>
            <option value="Maybe">Maybe</option>
            <option value="Skip">Skip</option>
            <option value="all">All</option>
          </select>
          <select name="days" defaultValue={days} className="input w-auto">
            {DAYS.map((d) => (
              <option key={d} value={d}>
                Last {d}d
              </option>
            ))}
          </select>
          <input name="min" type="number" min={0} max={100} defaultValue={min} className="input w-20" aria-label="Min score" />
          <label className="flex items-center gap-1">
            <input type="checkbox" name="tracked" value="1" defaultChecked={showTracked} /> tracked
          </label>
          <button className="btn-ghost">Filter</button>
        </form>
      </div>

      {matches.length === 0 ? (
        recent > 0 ? (
          <div className="card space-y-2">
            <p>
              <b>{recent} jobs were scored</b> in the last 30 days but are hidden by your filters (score below {min}
              {verdict === "notskip" ? " or marked Skip" : ""}).
            </p>
            <Link href="/?verdict=all&min=0&days=30" className="btn inline-flex">
              Show all scored jobs
            </Link>
          </div>
        ) : (
          <p className="card muted">No matches yet. New jobs are fetched and scored every 6 hours.</p>
        )
      ) : (
        <div className="space-y-3">
          {matches.map((m) => (
            <MatchCard key={m.job_id} m={m} />
          ))}
        </div>
      )}
    </div>
  );
}
