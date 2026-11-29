import { notFound } from "next/navigation";
import { sql, type MatchRow } from "@/lib/db";
import { saveNotes } from "@/lib/actions";
import { sourceLabel, timeAgo } from "@/lib/format";
import { ScoreBadge, VerdictChip } from "@/components/MatchCard";
import { StatusSelect } from "@/components/StatusSelect";

type Detail = Partial<MatchRow> & {
  job_id: string;
  title: string;
  company: string | null;
  location: string | null;
  url: string;
  source: string;
  description: string;
  salary: string | null;
  posted_at: Date | null;
  fetched_at: Date;
  is_remote: boolean;
  status: MatchRow["status"];
  notes: string | null;
};

export default async function JobPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^\d{1,18}$/.test(id)) notFound();
  const [job] = await sql<Detail[]>`
    select j.id as job_id, j.title, j.company, j.location, j.url, j.source, j.description, j.salary,
           j.posted_at, j.fetched_at, j.is_remote,
           m.score, m.verdict, m.why_fit, m.matched_skills, m.missing_skills, m.resume_tips,
           a.status, a.notes
    from jobs j
    left join matches m on m.job_id = j.id
    left join applications a on a.job_id = j.id
    where j.id = ${id}`;
  if (!job) notFound();

  return (
    <div className="space-y-5">
      <div className="card flex flex-wrap items-start gap-4">
        {job.score != null && <ScoreBadge score={job.score} large />}
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold">{job.title}</h1>
            {job.verdict && <VerdictChip verdict={job.verdict} />}
          </div>
          <p className="muted text-sm">
            {[job.company, job.location, job.is_remote && "Remote", job.salary, sourceLabel(job.source), timeAgo(job.posted_at ?? job.fetched_at)]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <div className="flex flex-wrap items-center gap-2 pt-2">
            <a href={job.url} target="_blank" rel="noopener noreferrer" className="btn">
              Apply on site ↗
            </a>
            <StatusSelect jobId={job.job_id} status={job.status} />
          </div>
        </div>
      </div>

      {job.score == null ? (
        <p className="card muted">This job hasn&apos;t been scored by the AI yet.</p>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <section className="card space-y-2 md:col-span-2">
            <h2 className="font-semibold">Why this verdict</h2>
            <p className="text-sm">{job.why_fit}</p>
          </section>
          <section className="card space-y-2">
            <h2 className="font-semibold text-emerald-700 dark:text-emerald-400">Skills you have</h2>
            <div className="flex flex-wrap gap-1.5">
              {job.matched_skills?.map((s) => (
                <span key={s} className="chip bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300">
                  {s}
                </span>
              ))}
            </div>
          </section>
          <section className="card space-y-2">
            <h2 className="font-semibold text-amber-700 dark:text-amber-400">Skills to improve</h2>
            <div className="flex flex-wrap gap-1.5">
              {job.missing_skills?.length ? (
                job.missing_skills.map((s) => (
                  <span key={s} className="chip bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300">
                    {s}
                  </span>
                ))
              ) : (
                <span className="text-sm muted">No major gaps</span>
              )}
            </div>
          </section>
          {job.resume_tips && job.resume_tips.length > 0 && (
            <section className="card space-y-2 md:col-span-2">
              <h2 className="font-semibold">Tailor your resume for this job</h2>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {job.resume_tips.map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}

      <form action={saveNotes.bind(null, job.job_id)} className="card space-y-2">
        <label htmlFor="notes" className="font-semibold">
          Notes
        </label>
        <textarea id="notes" name="notes" rows={3} defaultValue={job.notes ?? ""} className="input" placeholder="Recruiter name, referral, interview dates…" />
        <button className="btn-ghost">Save notes</button>
      </form>

      <section className="card space-y-2">
        <h2 className="font-semibold">Job description</h2>
        <div className="whitespace-pre-line text-sm leading-relaxed">{job.description || "No description provided by the source."}</div>
      </section>
    </div>
  );
}
