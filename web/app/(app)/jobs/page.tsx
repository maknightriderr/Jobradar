"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api, qs, useApi } from "@/lib/api";
import type { JobRow, Page } from "@/lib/types";
import { JobTable } from "@/components/JobTable";
import { SkippedJobs } from "@/components/SkippedJobs";
import { Button, Card, ErrorNote, Notice, PageHeader, Spinner } from "@/components/ui";

const EMPTY = { q: "", company: "", location: "", min_score: "", min_exp: "", max_exp: "", arrangement: "", days: "", salary: "", app_state: "", sort: "score" };

function ImportForm({ onDone }: { onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await api<{ new_job_ids: number[]; duplicates: number }>("jobs/import", { method: "POST", json: Object.fromEntries(f) });
      setMsg(r.new_job_ids.length ? "Imported. Matching runs in the background." : `Already known (duplicates: ${r.duplicates}).`);
      (e.target as HTMLFormElement).reset();
      onDone();
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="grid gap-3 md:grid-cols-2">
      <p className="text-sm muted md:col-span-2">For portals without an authorised API (LinkedIn, Naukri, iimjobs, company sites): paste the listing you found. The original link is kept.</p>
      <input name="title" required minLength={2} placeholder="Job title" className="input" />
      <input name="company" required placeholder="Company" className="input" />
      <input name="url" type="url" required placeholder="https://… original listing URL" className="input" />
      <input name="location" placeholder="Location (e.g. Noida)" className="input" />
      <input name="portal" placeholder="Found on (LinkedIn, Naukri…)" className="input" />
      <input name="salary_text" placeholder="Salary (if stated)" className="input" />
      <textarea name="description" required minLength={50} rows={5} placeholder="Full job description" className="input md:col-span-2" />
      <div className="flex items-center gap-3 md:col-span-2"><Button type="submit" busy={busy}>Import job</Button>{msg && <span className="text-sm text-emerald-600">{msg}</span>}</div>
      <div className="md:col-span-2"><ErrorNote error={err} /></div>
    </form>
  );
}

function Jobs() {
  const sp = useSearchParams();
  const [f, setF] = useState({ ...EMPTY, days: sp.get("days") ?? "" });
  const [applied, setApplied] = useState(f);
  const [offset, setOffset] = useState(0);
  const [showImport, setShowImport] = useState(false);
  const [showSkipped, setShowSkipped] = useState(false);
  const { data, error, loading, reload } = useApi<Page<JobRow>>(`jobs${qs({ ...applied, limit: 50, offset })}`);
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <>
      <PageHeader title="Job Discovery" subtitle="Every listing found by the scheduled scans and your imports, de-duplicated across sources."
        actions={<div className="flex gap-2">
          <Button variant="ghost" onClick={() => setShowSkipped(!showSkipped)}>{showSkipped ? "Hide skipped jobs" : "Skipped jobs & reasons"}</Button>
          <Button variant="ghost" onClick={() => setShowImport(!showImport)}>{showImport ? "Close import" : "Import a job"}</Button>
        </div>} />
      {showSkipped && <Card className="mb-4" title="Latest scan: what was skipped and why"><SkippedJobs /></Card>}
      {showImport && <Card className="mb-4" title="Manual import"><ImportForm onDone={reload} /></Card>}
      <form className="card mb-4 grid gap-2 md:grid-cols-4 lg:grid-cols-6" onSubmit={(e) => { e.preventDefault(); setOffset(0); setApplied(f); }}>
        <input aria-label="Search title, company, description" placeholder="Search…" value={f.q} onChange={set("q")} className="input lg:col-span-2" />
        <input aria-label="Company" placeholder="Company" value={f.company} onChange={set("company")} className="input" />
        <input aria-label="Location" placeholder="Location" value={f.location} onChange={set("location")} className="input" />
        <select aria-label="Minimum match" value={f.min_score} onChange={set("min_score")} className="input">
          <option value="">Any match</option><option value="90">90%+</option><option value="80">80%+</option><option value="70">70%+</option>
        </select>
        <select aria-label="Work arrangement" value={f.arrangement} onChange={set("arrangement")} className="input">
          <option value="">Remote / hybrid / office</option><option value="remote">Remote</option><option value="hybrid">Hybrid</option><option value="onsite">Office</option>
        </select>
        <input aria-label="Minimum years of experience" placeholder="Exp. from (yrs)" type="number" min={0} value={f.min_exp} onChange={set("min_exp")} className="input" />
        <input aria-label="Maximum years of experience" placeholder="Exp. to (yrs)" type="number" min={0} value={f.max_exp} onChange={set("max_exp")} className="input" />
        <select aria-label="Posted within" value={f.days} onChange={set("days")} className="input">
          <option value="">Any date</option><option value="1">Last 24 h</option><option value="3">Last 3 days</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option>
        </select>
        <select aria-label="Salary" value={f.salary} onChange={set("salary")} className="input">
          <option value="">Salary: any</option><option value="true">Salary stated</option>
        </select>
        <select aria-label="Application status" value={f.app_state} onChange={set("app_state")} className="input">
          <option value="">Any application status</option><option value="none">Not started</option><option value="PENDING_USER_APPROVAL">Pending approval</option><option value="APPROVED">Approved</option><option value="SUBMITTED">Submitted</option>
        </select>
        <select aria-label="Sort" value={f.sort} onChange={set("sort")} className="input">
          <option value="score">Best match first</option><option value="posted">Newest first</option>
        </select>
        <div className="flex gap-2"><Button type="submit">Apply</Button><Button variant="ghost" onClick={() => { setF(EMPTY); setApplied(EMPTY); setOffset(0); }}>Reset</Button></div>
      </form>
      <ErrorNote error={error} />
      {loading && !data ? <Spinner /> : data && (
        <>
          <p className="mb-2 text-sm muted">{data.total} jobs</p>
          <JobTable jobs={data.items} />
          <div className="mt-3 flex gap-2">
            <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</Button>
            <Button variant="ghost" disabled={offset + 50 >= data.total} onClick={() => setOffset(offset + 50)}>Next</Button>
          </div>
        </>
      )}
      <div className="mt-4"><Notice>Sources without an official API are never scraped. Use manual import for those portals; see Settings &amp; Integrations for source status.</Notice></div>
    </>
  );
}

export default function JobsPage() {
  return <Suspense fallback={<Spinner />}><Jobs /></Suspense>;
}
