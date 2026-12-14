"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api, qs, useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import type { Page } from "@/lib/types";
import { Button, Card, Empty, ErrorNote, Notice, PageHeader, Spinner } from "@/components/ui";

type Conn = { status: string; account_email: string | null; scopes: string[]; last_tested_at: string | null; last_synced_at: string | null; last_error: string | null; oauth_configured: boolean };
type Mail = { id: number; from_addr: string | null; subject: string | null; snippet: string | null; received_at: string | null; category: string; application_id: number | null; suggested_reply: string | null; reply_status: string; extracted: Record<string, unknown> };

function Reply({ m, onDone }: { m: Mail; onDone: () => void }) {
  const [text, setText] = useState(m.suggested_reply ?? "");
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function approve() {
    setErr(null);
    try { const r = await api<{ note: string }>(`emails/${m.id}/approve-reply`, { method: "POST", json: { text } }); setNote(r.note); onDone(); }
    catch (e) { setErr((e as Error).message); }
  }
  return (
    <div className="mt-2 space-y-2">
      <textarea className="input text-sm" rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label="Reply text" />
      <Button variant="ghost" disabled={text.trim().length < 5} onClick={approve}>Approve reply (saved as Gmail draft, never sent)</Button>
      {note && <p className="text-xs muted">{note}</p>}
      <ErrorNote error={err} />
    </div>
  );
}

function Gmail() {
  const sp = useSearchParams();
  const { data: c, reload } = useApi<Conn>("integrations/gmail");
  const [cat, setCat] = useState("");
  const { data: mails, loading, reload: reloadMails } = useApi<Page<Mail>>(`emails${qs({ category: cat, limit: 100 })}`);
  const [err, setErr] = useState<string | null>(sp.get("error") ? `Gmail connection failed (${sp.get("error")}). Please try again.` : null);
  const [msg, setMsg] = useState<string | null>(sp.get("connected") ? "Gmail connected and tested." : null);
  const [open, setOpen] = useState<number | null>(null);

  async function act(path: string, ok: string) {
    setErr(null); setMsg(null);
    try { const r = await api<{ authorization_url?: string }>(path, { method: "POST" }); if (r.authorization_url) { setMsg("Opening Google sign-in…"); window.location.href = r.authorization_url; await new Promise(() => {}); } setMsg(ok); reload(); reloadMails(); }
    catch (e) { setErr((e as Error).message); }
  }
  const connected = c?.status === "connected";
  return (
    <>
      <PageHeader title="Gmail Intelligence" subtitle="Reads application-related mail to detect confirmations, recruiter replies, interviews and offers. Read-only by default; replies are saved as drafts only after your approval." />
      <div className="mb-3 space-y-2"><ErrorNote error={err} />{msg && <Notice tone="good">{msg}</Notice>}</div>
      <Card title="Connection" className="mb-4">
        {!c ? <Spinner /> : (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span>Status: <b>{human(c.status)}</b>{c.account_email ? ` (${c.account_email})` : ""}</span>
            {c.last_tested_at && <span className="muted">tested {fmtDate(c.last_tested_at, true)}</span>}
            {c.last_synced_at && <span className="muted">synced {fmtDate(c.last_synced_at, true)}</span>}
            {c.last_error && <span className="text-rose-600">{c.last_error}</span>}
            <span className="ml-auto flex flex-wrap gap-2">
              {!c.oauth_configured ? <span className="muted">Google OAuth is not configured on the server yet.</span> : !connected ? (
                <>
                  <Button onClick={() => act("integrations/gmail/connect", "")}>Connect (read-only)</Button>
                  <Button variant="ghost" onClick={() => act("integrations/gmail/connect?with_compose=true", "")}>Connect with draft permission</Button>
                </>
              ) : (
                <>
                  <Button variant="ghost" onClick={() => act("integrations/gmail/sync", "Sync queued.")}>Sync now</Button>
                  <Button variant="ghost" onClick={() => act("integrations/gmail/test", "Connection tested.")}>Test</Button>
                  <Button variant="danger" onClick={() => act("integrations/gmail/disconnect", "Disconnected. Also remove access in your Google account settings.")}>Disconnect</Button>
                </>
              )}
            </span>
          </div>
        )}
      </Card>
      <div className="mb-3 flex gap-2">
        {["", "confirmation", "recruiter", "interview", "rejection", "offer", "other"].map((k) => (
          <button key={k} className={k === cat ? "btn" : "btn-ghost"} onClick={() => setCat(k)}>{k ? human(k) : "All"}</button>
        ))}
      </div>
      {loading && !mails ? <Spinner /> : mails?.items.length ? (
        <div className="space-y-2">
          {mails.items.map((m) => (
            <div key={m.id} className="card">
              <div className="flex flex-wrap items-center gap-2">
                <span className="chip bg-slate-100 dark:bg-slate-800">{human(m.category)}</span>
                <span className="font-medium">{m.subject ?? "(no subject)"}</span>
                <span className="text-xs muted">{m.from_addr} · {fmtDate(m.received_at, true)}</span>
                <span className="ml-auto text-xs muted">{human(m.reply_status)}</span>
              </div>
              <p className="mt-1 text-sm muted">{m.snippet}</p>
              {(m.suggested_reply || ["recruiter", "interview"].includes(m.category)) && (
                <button className="mt-1 text-sm text-indigo-600" onClick={() => setOpen(open === m.id ? null : m.id)}>{open === m.id ? "Hide reply" : "Review suggested reply"}</button>
              )}
              {open === m.id && <Reply m={m} onDone={reloadMails} />}
            </div>
          ))}
        </div>
      ) : <Empty>{connected ? "No application-related emails found yet." : "Connect Gmail to see application emails."}</Empty>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<Spinner />}><Gmail /></Suspense>;
}
