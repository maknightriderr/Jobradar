"use client";

import { useState } from "react";
import { api, qs, useApi } from "@/lib/api";
import type { Page } from "@/lib/types";
import { CompanyResearch, type Research } from "@/components/CompanyResearch";
import { Button, Card, ErrorNote, PageHeader, Spinner, Table } from "@/components/ui";

type Row = { id: number; name: string; industry: string | null; jobs: number; research: { id: number; confidence: string; created_at: string; summary: string } | null };
type Detail = { id: number; name: string; research: Research[]; jobs: { id: number; title: string; location: string | null }[] };

export default function Companies() {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const { data, error, loading } = useApi<Page<Row>>(`companies${qs({ q: query, limit: 100 })}`);
  const [sel, setSel] = useState<number | null>(null);
  const { data: d, reload } = useApi<Detail>(sel ? `companies/${sel}` : null);
  const [msg, setMsg] = useState<string | null>(null);
  async function research(id: number) {
    try { await api(`companies/${id}/research`, { method: "POST" }); setMsg("Research queued."); setTimeout(reload, 4000); } catch (e) { setMsg((e as Error).message); }
  }
  return (
    <>
      <PageHeader title="Company Intelligence" subtitle="Research on employers in your pipeline. Facts are cited; estimates and opinions are labelled." />
      <form className="mb-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(q); }}>
        <input className="input max-w-sm" placeholder="Search companies" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search companies" />
        <Button type="submit">Search</Button>
      </form>
      <ErrorNote error={error} />
      <div className="grid gap-4 lg:grid-cols-2">
        {loading && !data ? <Spinner /> : (
          <Table head={["Company", "Jobs", "Research", ""]} empty={!data?.items.length}>
            {data?.items.map((c) => (
              <tr key={c.id} className={sel === c.id ? "bg-indigo-50 dark:bg-indigo-950/30" : ""}>
                <td className="px-3 py-2 font-medium">{c.name}</td><td className="px-3 py-2">{c.jobs}</td>
                <td className="px-3 py-2 text-xs">{c.research ? `${c.research.confidence} confidence` : <span className="muted">none</span>}</td>
                <td className="px-3 py-2"><button className="text-indigo-600" onClick={() => setSel(c.id)}>View</button></td>
              </tr>
            ))}
          </Table>
        )}
        {sel && d && (
          <div className="space-y-3">
            <Card title={d.name} actions={<Button variant="ghost" onClick={() => research(d.id)}>Refresh research</Button>}>
              {msg && <p className="text-sm muted">{msg}</p>}
              <p className="text-sm">Open jobs: {d.jobs.map((j) => j.title).join(", ") || "none"}</p>
            </Card>
            <CompanyResearch r={d.research[0] ?? null} />
          </div>
        )}
      </div>
    </>
  );
}
