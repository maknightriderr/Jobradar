"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { Button, Card, Empty, ErrorNote, Notice, PageHeader, Spinner } from "@/components/ui";

type Suggestion = { priority: string; kind: "add" | "ask" | "fix"; area: string; title: string; detail: string; evidence: string | null };
type Issue = { type: string; value: string; message: string };
type Draft = { id: number; version_no: number; content_text: string; created_at: string } | null;
type Data = { built: { text: string; notes: string[]; unverified_items: number }; suggestions: Suggestion[]; draft: Draft };

const KIND_LABEL = { add: "Add — your profile shows it", ask: "Only if you really have it", fix: "Fix" } as const;
const KIND_TONE = { add: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300", ask: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300", fix: "bg-slate-100 dark:bg-slate-800" } as const;

export default function ResumeBuilder() {
  const { data, error, loading, reload } = useApi<Data>("resume-builder");
  const [text, setText] = useState("");
  const [sugs, setSugs] = useState<Suggestion[] | null>(null);
  const [issues, setIssues] = useState<Issue[] | null>(null);
  const [draft, setDraft] = useState<Draft>(null);
  const [accept, setAccept] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (data && !text) {
      setText(data.draft?.content_text ?? data.built.text);
      setDraft(data.draft);
      setSugs(data.suggestions);
    }
  }, [data, text]);

  async function check() {
    setErr(null); setMsg(null);
    try {
      const r = await api<{ suggestions: Suggestion[]; unverified: Issue[] }>("resume-builder/check", { method: "POST", json: { text } });
      setSugs(r.suggestions); setIssues(r.unverified);
    } catch (e) { setErr((e as Error).message); }
  }
  async function save() {
    setErr(null); setMsg(null);
    try {
      const r = await api<{ draft: Draft; unverified: Issue[] }>("resume-builder/save", { method: "POST", json: { text } });
      setDraft(r.draft); setIssues(r.unverified); setAccept(false);
      setMsg(`Saved as draft v${r.draft?.version_no}. Your master resume was not changed.`);
    } catch (e) { setErr((e as Error).message); }
  }
  async function makeMaster() {
    if (!draft) return;
    if (draft.content_text !== text) { setErr("Save your latest edits as a draft first."); return; }
    if (!confirm("Make this saved draft your approved master resume? A new master version is created; your original upload and older versions are kept.")) return;
    setErr(null); setMsg(null);
    try {
      await api(`resume-builder/${draft.id}/make-master`, { method: "POST", json: { confirm: true, accept_unverified: accept } });
      setMsg("Done. This draft is now your approved master (new version). Jobs will be re-scored on the next scan.");
    } catch (e) { setErr((e as Error).message); }
  }
  function regenerate() {
    if (!data) return;
    if (text !== data.built.text && !confirm("Replace the editor text with a fresh build from your profile? Unsaved edits are lost.")) return;
    setText(data.built.text);
  }

  if (loading && !data) return <Spinner />;
  if (!data) return <ErrorNote error={error} />;
  const groups = (["add", "ask", "fix"] as const).map((k) => [k, (sugs ?? []).filter((s) => s.kind === k)] as const);

  return (
    <>
      <PageHeader title="Resume Builder" subtitle="Builds an ATS-friendly resume only from your own profile, and shows what to add. Nothing is invented."
        actions={<Button variant="ghost" onClick={() => { setText(""); reload(); }}>Refresh</Button>} />
      <Notice>Saving creates a <b>DRAFT</b>. Your original upload and approved master are never changed unless you press &quot;Make this my master&quot; and confirm.</Notice>
      {data.built.notes.length > 0 && <div className="mt-3"><Notice tone="warn"><ul className="list-disc pl-4">{data.built.notes.map((n, i) => <li key={i}>{n}</li>)}</ul> <Link href="/profile" className="underline">Open Profile</Link></Notice></div>}
      <div className="mt-4 grid gap-4 lg:grid-cols-5">
        <Card title="Your resume" className="lg:col-span-3" actions={draft ? <span className="text-xs muted">Draft v{draft.version_no} · {fmtDate(draft.created_at, true)}</span> : undefined}>
          <textarea aria-label="Resume text" className="input font-mono text-xs" rows={32} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="mt-3 flex flex-wrap gap-2">
            <Button onClick={save} disabled={text.trim().length < 20}>Save draft</Button>
            <Button variant="ghost" onClick={check}>Check again</Button>
            <Button variant="ghost" onClick={regenerate}>Rebuild from profile</Button>
            {draft && <>
              <a className="btn-ghost" href={`/api/backend/resume-versions/${draft.id}/download?fmt=docx`}>Download DOCX</a>
              <a className="btn-ghost" href={`/api/backend/resume-versions/${draft.id}/download?fmt=pdf`}>Download PDF</a>
            </>}
          </div>
          {issues && issues.length > 0 && (
            <div className="mt-3"><Notice tone="warn">
              <div className="font-medium">Not found in your verified profile:</div>
              <ul className="list-disc pl-4">{issues.map((i, k) => <li key={k}>{i.message}</li>)}</ul>
              <label className="mt-2 flex items-center gap-2"><input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} /> I confirm these are true and I can back them up</label>
            </Notice></div>
          )}
          {issues && issues.length === 0 && <div className="mt-3"><Notice tone="good">Every number and certification in this text is in your verified profile.</Notice></div>}
          {draft && <div className="mt-3"><Button variant="ghost" onClick={makeMaster}>Make this my master</Button></div>}
          {msg && <div className="mt-3"><Notice tone="good">{msg}</Notice></div>}
          <ErrorNote error={err} />
        </Card>
        <Card title="What to add" className="lg:col-span-2">
          {!sugs?.length && <Empty>Nothing to add right now.</Empty>}
          <div className="space-y-4">
            {groups.map(([k, items]) => items.length > 0 && (
              <div key={k}>
                <div className="mb-1 text-xs font-semibold uppercase muted">{KIND_LABEL[k]}</div>
                <ul className="space-y-2">
                  {items.map((s, i) => (
                    <li key={i} className="rounded-lg border border-slate-200 p-2 text-sm dark:border-slate-800">
                      <div className="flex flex-wrap items-center gap-2"><span className={`chip ${KIND_TONE[k]}`}>{s.priority}</span><span className="font-medium">{s.title}</span></div>
                      <div className="text-xs muted">{s.area}</div>
                      <p className="mt-1 text-xs">{s.detail}</p>
                      {s.evidence && <p className="mt-1 text-xs muted">{s.evidence}</p>}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs muted">Keyword suggestions need support from several relevant jobs, never one unusual vacancy. Edit the text yourself; nothing here is added automatically.</p>
        </Card>
      </div>
    </>
  );
}
