"use client";

import { useState } from "react";
import { api, qs, useApi } from "@/lib/api";
import { ago, fmtDate, human, ms } from "@/lib/format";
import type { AgentTask, Page } from "@/lib/types";
import { Button, Card, ErrorNote, Notice, PageHeader, Spinner, StateBadge, Table } from "@/components/ui";

type AgentDef = {
  key: string; agent_no: number; name: string; purpose: string; status: string; current_task_id: number | null;
  last_task: AgentTask | null;
  metrics_7d: { tasks: number; succeeded: number; failed: number; active: number; success_rate: number | null; avg_duration_ms: number | null; cost_usd: number };
};
type Scan = { id: number; slot: string; trigger: string; status: string; attempt: number; started_at: string; finished_at: string | null; jobs_discovered: number; jobs_new: number; jobs_scored: number; jobs_qualified: number; error: string | null };
type TaskDetail = AgentTask & { children: AgentTask[]; logs: { id: number; level: string; message: string; created_at: string }[] };

function TaskPanel({ id, onClose }: { id: number; onClose: () => void }) {
  const { data: t, error } = useApi<TaskDetail>(`agents/tasks/${id}`, { refreshMs: 5000 });
  if (!t) return <Card title={`Task #${id}`}>{error ? <ErrorNote error={error} /> : <Spinner />}</Card>;
  return (
    <Card title={<>Task #{t.id} · {t.agent_key} <StateBadge state={t.status} /></>} actions={<button className="text-sm text-indigo-600" onClick={onClose}>Close</button>}>
      <dl className="grid grid-cols-2 gap-1 text-sm md:grid-cols-4">
        <dt className="muted">Started</dt><dd>{fmtDate(t.started_at, true)}</dd>
        <dt className="muted">Finished</dt><dd>{fmtDate(t.finished_at, true)}</dd>
        <dt className="muted">Duration</dt><dd>{ms(t.duration_ms)}</dd>
        <dt className="muted">Attempts</dt><dd>{t.attempts}</dd>
        <dt className="muted">Parent</dt><dd>{t.parent_task_id ? `#${t.parent_task_id}` : "—"}</dd>
        <dt className="muted">Run</dt><dd className="truncate">{t.run_id ?? "—"}</dd>
      </dl>
      {t.error && <div className="mt-2"><ErrorNote error={t.error} /></div>}
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div><div className="text-xs font-medium muted">Input</div><pre className="max-h-60 overflow-auto rounded bg-slate-50 p-2 text-xs dark:bg-slate-950">{JSON.stringify(t.input, null, 2)}</pre></div>
        <div><div className="text-xs font-medium muted">Output</div><pre className="max-h-60 overflow-auto rounded bg-slate-50 p-2 text-xs dark:bg-slate-950">{JSON.stringify(t.output, null, 2)}</pre></div>
      </div>
      {!!t.children.length && (
        <div className="mt-3"><div className="text-xs font-medium muted">Child tasks</div>
          <ul className="text-sm">{t.children.map((c) => <li key={c.id}>#{c.id} {c.agent_key} <StateBadge state={c.status} /> {ms(c.duration_ms)}</li>)}</ul>
        </div>
      )}
      <div className="mt-3"><div className="text-xs font-medium muted">Log</div>
        <ul className="max-h-48 overflow-auto text-xs">{t.logs.map((l) => <li key={l.id}><span className="muted">{fmtDate(l.created_at, true)}</span> [{l.level}] {l.message}</li>)}</ul>
      </div>
    </Card>
  );
}

export default function Agents() {
  const { data: agents, error, loading } = useApi<AgentDef[]>("agents", { refreshMs: 10000 });
  const [filter, setFilter] = useState({ agent: "", status: "" });
  const { data: tasks, reload: reloadTasks } = useApi<Page<AgentTask>>(`agents/tasks${qs({ ...filter, limit: 50 })}`, { refreshMs: 10000 });
  const { data: scans, reload: reloadScans } = useApi<{ items: Scan[]; timezone: string }>("agents/scans?limit=10", { refreshMs: 15000 });
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function runNow() {
    setBusy(true); setMsg(null);
    try { const r = await api<{ scan_id: number }>("agents/run-now", { method: "POST" }); setMsg({ ok: true, text: `Scan #${r.scan_id} queued.` }); reloadScans(); }
    catch (e) { setMsg({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }
  async function retry(id: number) {
    try { await api(`agents/tasks/${id}/retry`, { method: "POST" }); setMsg({ ok: true, text: `Task #${id} queued for retry. The worker picks it up within a few seconds.` }); reloadTasks(); } catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
  }

  return (
    <>
      <PageHeader title="Agent Command Center" subtitle="Live status of every agent (refreshes automatically)." actions={<Button busy={busy} onClick={runNow}>Run scan now</Button>} />
      {msg && <div className="mb-3">{msg.ok ? <Notice tone="good">{msg.text}</Notice> : <ErrorNote error={msg.text} />}</div>}
      <ErrorNote error={error} />
      {loading && !agents ? <Spinner /> : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {agents?.map((a) => (
            <div key={a.key} className="card">
              <div className="flex items-start justify-between gap-2">
                <div><div className="text-xs muted">{a.agent_no ? `Agent ${a.agent_no}` : "Orchestrator"}</div><div className="font-medium">{a.name}</div></div>
                <StateBadge state={a.status} />
              </div>
              <p className="mt-1 text-xs muted">{a.purpose}</p>
              <dl className="mt-2 grid grid-cols-3 gap-1 text-xs">
                <div><dt className="muted">7d tasks</dt><dd>{a.metrics_7d.tasks}</dd></div>
                <div><dt className="muted">Success</dt><dd>{a.metrics_7d.success_rate != null ? `${a.metrics_7d.success_rate}%` : "—"}</dd></div>
                <div><dt className="muted">Avg time</dt><dd>{ms(a.metrics_7d.avg_duration_ms)}</dd></div>
              </dl>
              {a.last_task && (
                <button className="mt-2 w-full text-left text-xs hover:text-indigo-600" onClick={() => setOpen(a.current_task_id ?? a.last_task!.id)}>
                  Last: #{a.last_task.id} {human(a.last_task.status)} {ago(a.last_task.created_at)}{a.last_task.error ? ` — ${a.last_task.error.slice(0, 80)}` : ""}
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {open && <div className="mt-4"><TaskPanel id={open} onClose={() => setOpen(null)} /></div>}

      <Card title={`Scheduled scans (${scans?.timezone ?? "Asia/Kolkata"}: 09:00 and 18:00)`} className="mt-6">
        <Table head={["Scan", "Slot", "Trigger", "Status", "Started", "Finished", "Found / new", "Scored / qualified", "Error"]} empty={!scans?.items.length}>
          {scans?.items.map((s) => (
            <tr key={s.id}><td className="px-3 py-2">#{s.id}</td><td className="px-3 py-2">{human(s.slot)}</td><td className="px-3 py-2">{s.trigger}</td>
              <td className="px-3 py-2"><StateBadge state={s.status} /> {s.attempt > 1 && <span className="text-xs muted">attempt {s.attempt}</span>}</td>
              <td className="px-3 py-2">{fmtDate(s.started_at, true)}</td><td className="px-3 py-2">{fmtDate(s.finished_at, true)}</td>
              <td className="px-3 py-2">{s.jobs_discovered} / {s.jobs_new}</td><td className="px-3 py-2">{s.jobs_scored ?? 0} / {s.jobs_qualified ?? 0}</td>
              <td className="px-3 py-2 text-xs text-rose-600">{s.error}</td></tr>
          ))}
        </Table>
      </Card>

      <Card title="Execution history" className="mt-6" actions={
        <div className="flex gap-2">
          <select aria-label="Agent" className="input" value={filter.agent} onChange={(e) => setFilter({ ...filter, agent: e.target.value })}>
            <option value="">All agents</option>{agents?.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}
          </select>
          <select aria-label="Status" className="input" value={filter.status} onChange={(e) => setFilter({ ...filter, status: e.target.value })}>
            <option value="">Any status</option>{["queued", "running", "retrying", "succeeded", "failed"].map((s) => <option key={s}>{s}</option>)}
          </select>
        </div>}>
        <Table head={["Task", "Agent", "Status", "Created", "Duration", "Cost", "Parent", "Error", ""]} empty={!tasks?.items.length}>
          {tasks?.items.map((t) => (
            <tr key={t.id} className="hover:bg-slate-50 dark:hover:bg-slate-900">
              <td className="px-3 py-2"><button className="text-indigo-600" onClick={() => setOpen(t.id)}>#{t.id}</button></td>
              <td className="px-3 py-2">{t.agent_key}</td><td className="px-3 py-2"><StateBadge state={t.status} /></td>
              <td className="px-3 py-2">{fmtDate(t.created_at, true)}</td><td className="px-3 py-2">{ms(t.duration_ms)}</td>
              <td className="px-3 py-2">{t.cost_usd ? `$${Number(t.cost_usd).toFixed(4)}` : "—"}</td>
              <td className="px-3 py-2">{t.parent_task_id ? <button className="text-indigo-600" onClick={() => setOpen(t.parent_task_id!)}>#{t.parent_task_id}</button> : "—"}</td>
              <td className="max-w-xs truncate px-3 py-2 text-xs text-rose-600" title={t.error ?? ""}>{t.error}</td>
              <td className="px-3 py-2">{t.status === "failed" && <Button variant="ghost" onClick={() => retry(t.id)}>Retry</Button>}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
