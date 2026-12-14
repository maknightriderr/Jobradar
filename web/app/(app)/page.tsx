"use client";

import Link from "next/link";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApi } from "@/lib/api";
import { ago, fmtDate, human } from "@/lib/format";
import { Card, ErrorNote, Notice, PageHeader, Spinner, Stat, StateBadge } from "@/components/ui";

type Analytics = {
  total_jobs: number; new_jobs_today: number; jobs_80_plus: number; excellent_matches: number;
  pending_approval: number; in_preparation: number; approved_not_submitted: number; submitted: number;
  recruiter_responses: number; interviews_scheduled: number; offers: number; resume_improvements_pending: number;
  agent_tasks_24h: Record<string, number>; application_states: Record<string, number>;
  discovery_trend: { date: string; jobs: number; matches_80: number }[];
  score_distribution: { classification: string; count: number }[];
  last_scan: { slot: string; status: string; started_at: string; finished_at: string | null; jobs_new: number; jobs_discovered: number; error: string | null } | null;
  profile_verified: boolean;
};

const CLASS_ORDER = ["Excellent Match", "Strong Match", "Moderate Match", "Low Match"];
const CLASS_COLOR: Record<string, string> = { "Excellent Match": "#059669", "Strong Match": "#4f46e5", "Moderate Match": "#d97706", "Low Match": "#94a3b8" };

export default function Dashboard() {
  const { data, error, loading } = useApi<Analytics>("analytics", { refreshMs: 30000 });
  if (loading && !data) return <Spinner />;
  if (!data) return <ErrorNote error={error} />;
  const agents = data.agent_tasks_24h;
  const dist = CLASS_ORDER.map((c) => ({ classification: c.replace(" Match", ""), count: data.score_distribution.find((d) => d.classification === c)?.count ?? 0, fill: CLASS_COLOR[c] }));
  return (
    <>
      <PageHeader title="Executive Dashboard" subtitle="Live figures from your database. Scans run at 09:00 and 18:00 IST." />
      {!data.profile_verified && (
        <div className="mb-4"><Notice tone="warn">Your candidate profile is not verified yet. <Link className="underline" href="/profile">Review and verify it</Link> so matching and documents use confirmed facts only.</Notice></div>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Stat label="Jobs discovered" value={data.total_jobs} href="/jobs" />
        <Stat label="New today" value={data.new_jobs_today} href="/jobs?days=1" />
        <Stat label="Matching 80%+" value={data.jobs_80_plus} href="/recommended" tone="good" />
        <Stat label="Excellent (90%+)" value={data.excellent_matches} href="/recommended?min=90" tone="good" />
        <Stat label="Pending approval" value={data.pending_approval} href="/approvals" tone={data.pending_approval ? "warn" : undefined} />
        <Stat label="Submitted" value={data.submitted} href="/tracker" />
        <Stat label="In preparation" value={data.in_preparation} href="/approvals" />
        <Stat label="Recruiter responses" value={data.recruiter_responses} href="/gmail" />
        <Stat label="Interviews" value={data.interviews_scheduled} href="/interviews" />
        <Stat label="Offers" value={data.offers} href="/tracker" tone={data.offers ? "good" : undefined} />
        <Stat label="Resume improvements" value={data.resume_improvements_pending} hint="awaiting your decision" href="/resume-intelligence" />
        <Stat label="Agent failures (24h)" value={agents.failed ?? 0} href="/agents" tone={agents.failed ? "bad" : undefined} hint={`${agents.succeeded ?? 0} succeeded · ${(agents.running ?? 0) + (agents.queued ?? 0)} active`} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card title="Discovery – last 14 days" className="lg:col-span-2">
          {data.discovery_trend.length ? (
            <div className="h-64" role="img" aria-label="New jobs and 80%+ matches per day">
              <ResponsiveContainer>
                <AreaChart data={data.discovery_trend}>
                  <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                  <XAxis dataKey="date" tickFormatter={(d) => d.slice(5)} fontSize={12} />
                  <YAxis allowDecimals={false} fontSize={12} />
                  <Tooltip />
                  <Area type="monotone" dataKey="jobs" name="New jobs" stroke="#64748b" fill="#64748b" fillOpacity={0.15} />
                  <Area type="monotone" dataKey="matches_80" name="80%+ matches" stroke="#4f46e5" fill="#4f46e5" fillOpacity={0.3} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : <p className="text-sm muted">No jobs discovered in the last 14 days yet.</p>}
        </Card>
        <Card title="Match quality">
          <div className="h-64" role="img" aria-label="Jobs per match classification">
            <ResponsiveContainer>
              <BarChart data={dist} layout="vertical" margin={{ left: 10 }}>
                <XAxis type="number" allowDecimals={false} fontSize={12} />
                <YAxis type="category" dataKey="classification" width={80} fontSize={12} />
                <Tooltip />
                <Bar dataKey="count" name="Jobs">{dist.map((d) => <Cell key={d.classification} fill={d.fill} />)}</Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Latest scan" actions={<Link href="/agents" className="text-sm text-indigo-600">Command center →</Link>}>
          {data.last_scan ? (
            <dl className="grid grid-cols-2 gap-2 text-sm">
              <dt className="muted">Slot</dt><dd>{human(data.last_scan.slot)}</dd>
              <dt className="muted">Status</dt><dd><StateBadge state={data.last_scan.status} /></dd>
              <dt className="muted">Started</dt><dd>{fmtDate(data.last_scan.started_at, true)} ({ago(data.last_scan.started_at)})</dd>
              <dt className="muted">Found / new</dt><dd>{data.last_scan.jobs_discovered} / {data.last_scan.jobs_new}</dd>
              {data.last_scan.error && <><dt className="muted">Error</dt><dd className="text-rose-600">{data.last_scan.error}</dd></>}
            </dl>
          ) : <p className="text-sm muted">No scan has run yet.</p>}
        </Card>
        <Card title="Applications by stage">
          <ul className="space-y-1 text-sm">
            {Object.entries(data.application_states).map(([s, n]) => (
              <li key={s} className="flex items-center justify-between"><StateBadge state={s} /><span className="tabular-nums">{n}</span></li>
            ))}
            {!Object.keys(data.application_states).length && <li className="muted">No applications yet.</li>}
          </ul>
        </Card>
      </div>
    </>
  );
}
