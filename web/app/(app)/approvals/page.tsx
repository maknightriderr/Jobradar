"use client";

import Link from "next/link";
import { useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import type { AppSummary } from "@/lib/types";
import { Card, Empty, ErrorNote, PageHeader, ScoreBadge, Spinner, StateBadge } from "@/components/ui";

type Queue = { items: AppSummary[]; preparing: { application_id: number; state: string; title: string; company: string }[] };

export default function Approvals() {
  const { data, error, loading } = useApi<Queue>("approvals", { refreshMs: 20000 });
  if (loading && !data) return <Spinner />;
  const pending = data?.items.filter((a) => a.state === "PENDING_USER_APPROVAL") ?? [];
  const other = data?.items.filter((a) => a.state !== "PENDING_USER_APPROVAL") ?? [];
  return (
    <>
      <PageHeader title="Application Approval Center" subtitle="Every prepared application waits here. Nothing is submitted, and no email is sent, without your explicit approval of the exact version." />
      <ErrorNote error={error} />
      <h2 className="mb-2 text-sm font-semibold">Waiting for your decision ({pending.length})</h2>
      {pending.length ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {pending.map((a) => (
            <Link key={a.id} href={`/approvals/${a.id}`} className="card block hover:border-indigo-400">
              <div className="flex items-start justify-between gap-2"><span className="font-medium">{a.job.title}</span><ScoreBadge score={a.score} /></div>
              <p className="text-sm muted">{a.job.company} · {a.job.location ?? "—"}</p>
              <p className="mt-2 text-xs muted">Version {a.version_no} · {a.classification}{a.job.deadline ? ` · deadline ${fmtDate(a.job.deadline)}` : ""}</p>
            </Link>
          ))}
        </div>
      ) : <Empty>No applications are waiting for approval.</Empty>}

      {!!other.length && (
        <>
          <h2 className="mb-2 mt-6 text-sm font-semibold">Needs attention</h2>
          <div className="space-y-2">
            {other.map((a) => (
              <Link key={a.id} href={`/approvals/${a.id}`} className="card flex items-center justify-between gap-3 hover:border-indigo-400">
                <span><span className="font-medium">{a.job.title}</span> <span className="text-sm muted">· {a.job.company}</span></span>
                <StateBadge state={a.state} />
              </Link>
            ))}
          </div>
        </>
      )}

      <Card title={`Being prepared by the agents (${data?.preparing.length ?? 0})`} className="mt-6">
        <ul className="space-y-1 text-sm">
          {data?.preparing.map((p) => <li key={p.application_id} className="flex justify-between"><span>{p.title} · <span className="muted">{p.company}</span></span><span className="text-xs muted">{human(p.state)}</span></li>)}
          {!data?.preparing.length && <li className="muted">Nothing in preparation.</li>}
        </ul>
      </Card>
    </>
  );
}
