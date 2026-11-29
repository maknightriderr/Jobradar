import Link from "next/link";
import { sql } from "@/lib/db";
import { STATUSES, type Status } from "@/lib/types";
import { timeAgo } from "@/lib/format";
import { StatusSelect } from "@/components/StatusSelect";

type Row = {
  job_id: string;
  title: string;
  company: string | null;
  url: string;
  status: Status;
  score: number | null;
  updated_at: Date;
};

export default async function TrackerPage() {
  const rows = await sql<Row[]>`
    select a.job_id, a.status, a.updated_at, j.title, j.company, j.url, m.score
    from applications a join jobs j on j.id = a.job_id left join matches m on m.job_id = a.job_id
    order by a.updated_at desc`;

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold">Application tracker</h1>
      {rows.length === 0 && (
        <p className="card muted">Nothing tracked yet. Use the “Track…” dropdown on any match to save or mark it applied.</p>
      )}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {STATUSES.map((status) => {
          const items = rows.filter((r) => r.status === status);
          if (!items.length) return null;
          return (
            <section key={status} className="space-y-2">
              <h2 className="font-semibold">
                {status} <span className="muted">({items.length})</span>
              </h2>
              {items.map((r) => (
                <div key={r.job_id} className="card space-y-1.5 p-3">
                  <Link href={`/jobs/${r.job_id}`} className="block font-medium hover:text-indigo-600">
                    {r.title}
                  </Link>
                  <p className="text-xs muted">
                    {[r.company, r.score != null && `score ${r.score}`, `updated ${timeAgo(r.updated_at)}`].filter(Boolean).join(" · ")}
                  </p>
                  <StatusSelect jobId={r.job_id} status={r.status} />
                </div>
              ))}
            </section>
          );
        })}
      </div>
    </div>
  );
}
