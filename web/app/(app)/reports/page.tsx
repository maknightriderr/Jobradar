"use client";

import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import { ReportView } from "@/components/ReportView";
import { Button, Card, Empty, ErrorNote, Notice, PageHeader, Spinner } from "@/components/ui";

type Row = { id: number; kind: string; title: string; period_key: string; created_at: string; summary: Record<string, number> };

export default function Reports() {
  const { data, error, loading, reload } = useApi<Row[]>("reports?kind=morning,evening,weekly,scan&limit=60");
  const [sel, setSel] = useState<number | null>(null);
  const { data: rep } = useApi<{ title: string; content: Record<string, unknown>; created_at: string }>(sel ? `reports/${sel}` : null);
  const [msg, setMsg] = useState<string | null>(null);
  async function gen(kind: string) {
    try { await api("reports/generate", { method: "POST", json: { kind } }); setMsg(`${human(kind)} report queued.`); setTimeout(reload, 5000); } catch (e) { setMsg((e as Error).message); }
  }
  return (
    <>
      <PageHeader title="Reports & Analytics" subtitle="Morning and evening scan reports and weekly career intelligence, generated from your data."
        actions={<><Button variant="ghost" onClick={() => gen("morning")}>Morning report</Button><Button variant="ghost" onClick={() => gen("evening")}>Evening report</Button><Button onClick={() => gen("weekly")}>Weekly report</Button></>} />
      {msg && <div className="mb-3"><Notice>{msg}</Notice></div>}
      <ErrorNote error={error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-2">
          {loading && !data ? <Spinner /> : data?.length ? data.map((r) => (
            <button key={r.id} onClick={() => setSel(r.id)} className={`card block w-full text-left hover:border-indigo-400 ${sel === r.id ? "border-indigo-500" : ""}`}>
              <div className="text-sm font-medium">{r.title}</div>
              <div className="text-xs muted">{human(r.kind)} · {fmtDate(r.created_at, true)}</div>
            </button>
          )) : <Empty>No reports yet. They are created after each scheduled scan.</Empty>}
        </div>
        <div className="lg:col-span-2">
          {rep ? <Card title={rep.title}><ReportView content={rep.content} /></Card> : <Card><p className="text-sm muted">Select a report.</p></Card>}
        </div>
      </div>
    </>
  );
}
