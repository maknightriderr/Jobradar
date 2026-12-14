"use client";

import Link from "next/link";
import { useState } from "react";
import { Download } from "lucide-react";
import { api, useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import type { AppSummary, Page } from "@/lib/types";
import { Button, Card, ErrorNote, Notice, PageHeader, Spinner, StateBadge } from "@/components/ui";

type ResumeRow = { id: number; kind: string; label: string; role_family: string | null; job_id: number | null; is_draft: boolean; current_version: { id: number; version_no: number; created_at: string } | null };
type Version = { id: number; version_no: number; created_at: string; created_by: string; change_summary: string | null; approved_at: string | null; file_name: string | null };

function Upload({ onDone }: { onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await api<{ approved_master_updated: boolean }>("resumes/upload", { method: "POST", body: new FormData(e.currentTarget) });
      setMsg(r.approved_master_updated ? "Uploaded. Your profile is being extracted; review and verify it on the Profile page." : "Uploaded as a new original version. Your approved master was not changed.");
      onDone();
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="space-y-3">
      <input type="file" name="file" required accept=".pdf,.docx,.txt" className="block text-sm" aria-label="Resume file" />
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="promote_to_master" value="true" /> Also make this upload my approved master resume</label>
      <Button type="submit" busy={busy}>Upload resume</Button>
      {msg && <Notice tone="good">{msg}</Notice>}
      <ErrorNote error={err} />
      <p className="text-xs muted">PDF, DOCX or TXT, max 5 MB. Files with scripts or macros are rejected. Scanned-image PDFs cannot be read.</p>
    </form>
  );
}

function Versions({ r, onChange }: { r: ResumeRow; onChange: () => void }) {
  const { data } = useApi<Version[]>(`resume-versions?resume_id=${r.id}`);
  const [err, setErr] = useState<string | null>(null);
  async function restore(id: number) {
    if (!confirm("Make this version your approved master? A new master version will be created.")) return;
    try { await api(`resume-versions/${id}/restore`, { method: "POST" }); onChange(); } catch (e) { setErr((e as Error).message); }
  }
  return (
    <div className="mt-2">
      <ErrorNote error={err} />
      <ul className="space-y-1 text-sm">
        {data?.map((v) => (
          <li key={v.id} className="flex flex-wrap items-center gap-2">
            <span className="font-medium">v{v.version_no}</span><span className="muted">{fmtDate(v.created_at, true)} · {v.created_by}</span>
            <span className="truncate">{v.change_summary}</span>
            <span className="ml-auto flex gap-2">
              <a className="text-xs text-indigo-600" href={`/api/backend/resume-versions/${v.id}/download?fmt=docx`}><Download className="inline h-3 w-3" /> DOCX</a>
              <a className="text-xs text-indigo-600" href={`/api/backend/resume-versions/${v.id}/download?fmt=pdf`}>PDF</a>
              {v.file_name && r.kind === "original_master" && <a className="text-xs text-indigo-600" href={`/api/backend/resume-versions/${v.id}/download?fmt=original`}>Original file</a>}
              {["approved_master", "original_master"].includes(r.kind) && r.current_version?.id !== v.id && <button className="text-xs text-indigo-600" onClick={() => restore(v.id)}>Make master</button>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function Studio() {
  const { data: resumes, error, loading, reload } = useApi<ResumeRow[]>("resumes");
  const { data: apps } = useApi<Page<AppSummary>>("applications?limit=50");
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <PageHeader title="Resume & Cover Letter Studio" subtitle="Your master resume, role variants and the job-specific drafts the agents prepared." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Upload resume"><Upload onDone={reload} /></Card>
        <Card title="Resumes" className="lg:col-span-2">
          <ErrorNote error={error} />
          {loading && !resumes ? <Spinner /> : (
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {resumes?.map((r) => (
                <li key={r.id} className="py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{r.label}</span>
                    <span className="chip bg-slate-100 dark:bg-slate-800">{human(r.kind)}</span>
                    {r.is_draft && <span className="chip bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300">DRAFT</span>}
                    <span className="text-xs muted">v{r.current_version?.version_no ?? "–"}</span>
                    <button className="ml-auto text-sm text-indigo-600" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? "Hide versions" : "Versions"}</button>
                  </div>
                  {open === r.id && <Versions r={r} onChange={reload} />}
                </li>
              ))}
              {!resumes?.length && <li className="py-4 text-sm muted">No resume uploaded yet.</li>}
            </ul>
          )}
        </Card>
      </div>
      <Card title="Job-specific application packages" className="mt-4">
        <p className="mb-2 text-xs muted">Tailored resumes and cover letters are drafts tied to one job; review and download them in the Approval Center.</p>
        <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
          {apps?.items.map((a) => (
            <li key={a.id} className="flex items-center gap-2 py-2">
              <Link href={`/approvals/${a.id}`} className="font-medium hover:text-indigo-600">{a.job.title}</Link>
              <span className="muted">· {a.job.company} · v{a.version_no}</span><span className="ml-auto"><StateBadge state={a.state} /></span>
            </li>
          ))}
          {!apps?.items.length && <li className="py-3 muted">No applications prepared yet.</li>}
        </ul>
      </Card>
    </>
  );
}
