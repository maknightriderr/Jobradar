"use client";

import Link from "next/link";
import { use, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, ExternalLink } from "lucide-react";
import { api, useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import type { Answer, Doc, MatchDetail, Submission } from "@/lib/types";
import { CompanyResearch, type Research } from "@/components/CompanyResearch";
import { MatchBreakdown } from "@/components/MatchBreakdown";
import { Button, Card, ErrorNote, List, Notice, PageHeader, Spinner, StateBadge } from "@/components/ui";

type Preview = {
  id: number; state: string; version_no: number; version_hash: string | null; salary_expectation: string | null;
  validation: { passed?: boolean; issues?: { code: string; message: string }[]; warnings?: { code: string; message: string }[] };
  change_request: string | null; tracking_status: string | null;
  job: { id: number; title: string; company_name: string; location: string | null; url: string; deadline: string | null; is_active: boolean; salary_text: string | null };
  apply_url: string; match: MatchDetail | null; company_research: Research | null;
  documents: Doc[]; answers: Answer[]; employment: { title: string; company: string; start_date: string | null; end_date: string | null; is_current: boolean }[];
  qualifications: string[]; approvals: { id: number; decision: string; version_no: number; created_at: string; revoked_at: string | null; consumed_at: string | null; comment: string | null }[];
  submissions: Submission[]; history: { from_state: string | null; to_state: string; actor: string; reason: string | null; created_at: string }[];
  can_approve: boolean;
};

export default function ApplicationReview({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: a, error, loading, reload } = useApi<Preview>(`applications/${id}`, { refreshMs: 15000 });
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [declOk, setDeclOk] = useState<Record<string, boolean>>({});
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [confirmRef, setConfirmRef] = useState("");

  async function run(label: string, fn: () => Promise<unknown>, okMsg: string) {
    setBusy(label); setErr(null); setMsg(null);
    try { await fn(); setMsg(okMsg); await reload(); } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  }

  if (loading && !a) return <Spinner />;
  if (!a) return <ErrorNote error={error} />;
  const decisionBody = { application_id: a.id, version_no: a.version_no, version_hash: a.version_hash, comment: comment || null };
  const declarations = a.answers.filter((x) => x.is_declaration);
  const missing = a.answers.filter((x) => x.mandatory && (x.requires_user_input || !x.answer));
  const awaiting = a.submissions.find((s) => s.status === "awaiting_user_confirmation");
  const pending = a.state === "PENDING_USER_APPROVAL";
  const canSubmit = a.state === "APPROVED" || a.state === "SUBMISSION_FAILED";
  const allDeclOk = declarations.every((d) => declOk[d.field_key]);

  return (
    <>
      <PageHeader title={a.job.title} subtitle={<>{a.job.company_name} · {a.job.location ?? "—"} · <StateBadge state={a.state} /> · version {a.version_no}</>}
        actions={<a className="btn-ghost" href={a.job.url} target="_blank" rel="noopener noreferrer nofollow">Original listing <ExternalLink className="ml-1 h-3.5 w-3.5" /></a>} />
      <div className="mb-4 space-y-2">
        <ErrorNote error={err} />
        {msg && <Notice tone="good">{msg}</Notice>}
        {a.validation?.issues?.length ? <Notice tone="warn"><b>Quality check found problems:</b><List items={a.validation.issues.map((i) => i.message)} /></Notice> : null}
        {a.validation?.warnings?.length ? <Notice><List items={a.validation.warnings.map((i) => i.message)} /></Notice> : null}
        {a.change_request && a.state !== "PENDING_USER_APPROVAL" && <Notice>Your requested changes: {a.change_request}</Notice>}
        {!a.job.is_active && <Notice tone="warn">The job appears to be closed.</Notice>}
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          {a.documents.map((d) => (
            <Card key={d.id} title={<>{human(d.kind)} <span className="chip ml-2 bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300">DRAFT – job-specific</span></>}
              actions={<span className="flex gap-2">
                <a className="btn-ghost" href={`/api/backend/applications/${a.id}/documents/${d.id}/download?fmt=docx`}><Download className="mr-1 h-3.5 w-3.5" />DOCX</a>
                <a className="btn-ghost" href={`/api/backend/applications/${a.id}/documents/${d.id}/download?fmt=pdf`}><Download className="mr-1 h-3.5 w-3.5" />PDF</a>
              </span>}>
              <div className="prose-doc max-h-[28rem] overflow-y-auto">{d.content_text}</div>
            </Card>
          ))}
          {!a.documents.length && <Card title="Documents"><p className="text-sm muted">The agents are still preparing the documents.</p></Card>}

          <Card title="Application form answers">
            <p className="mb-3 text-xs muted">Answers come only from your verified profile and settings. Editing any answer creates a new version that is re-checked and needs a fresh approval.</p>
            <div className="space-y-3">
              {a.answers.map((x) => (
                <div key={x.id}>
                  <label className="label" htmlFor={`ans-${x.id}`}>
                    {x.question} {x.mandatory && <span className="text-rose-600">*</span>} {x.is_declaration && <span className="chip ml-1 bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300">declaration</span>}
                    <span className="ml-2 text-xs font-normal muted">source: {x.source}</span>
                  </label>
                  <input id={`ans-${x.id}`} className="input" value={edits[x.field_key] ?? x.answer ?? ""} placeholder={x.requires_user_input ? "Needs your answer" : ""}
                    onChange={(e) => setEdits({ ...edits, [x.field_key]: e.target.value })} disabled={!["PENDING_USER_APPROVAL", "APPROVED", "SUBMISSION_FAILED"].includes(a.state)} />
                </div>
              ))}
            </div>
            {Object.keys(edits).length > 0 && (
              <div className="mt-3 flex gap-2">
                <Button busy={busy === "answers"} onClick={() => run("answers", () => api(`applications/${a.id}/answers`, { method: "PUT", json: { answers: edits } }).then(() => setEdits({})), "Saved as a new version. It will be re-validated and then needs your approval.")}>Save answers (new version)</Button>
                <Button variant="ghost" onClick={() => setEdits({})}>Discard</Button>
              </div>
            )}
          </Card>
          {a.match && <MatchBreakdown m={a.match} />}
        </div>

        <div className="space-y-4">
          <Card title="Your decision">
            {pending ? (
              <div className="space-y-3">
                <ul className="space-y-1 text-sm">
                  <li className="flex items-center gap-2">{a.documents.length >= 2 ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : <AlertTriangle className="h-4 w-4 text-amber-600" />} Tailored resume and cover letter</li>
                  <li className="flex items-center gap-2">{missing.length ? <AlertTriangle className="h-4 w-4 text-amber-600" /> : <CheckCircle2 className="h-4 w-4 text-emerald-600" />} {missing.length ? `${missing.length} mandatory answer(s) missing` : "All mandatory answers present"}</li>
                  <li className="flex items-center gap-2">{a.validation?.passed ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : <AlertTriangle className="h-4 w-4 text-amber-600" />} Quality check {a.validation?.passed ? "passed" : "not passed"}</li>
                </ul>
                {declarations.length > 0 && (
                  <fieldset className="rounded-lg border border-rose-200 p-3 dark:border-rose-900">
                    <legend className="px-1 text-xs font-semibold text-rose-700 dark:text-rose-300">Separate authorisation required</legend>
                    {declarations.map((d) => (
                      <label key={d.field_key} className="flex items-start gap-2 text-sm">
                        <input type="checkbox" className="mt-1" checked={!!declOk[d.field_key]} onChange={(e) => setDeclOk({ ...declOk, [d.field_key]: e.target.checked })} />
                        <span>I authorise this declaration: “{d.question}” = <b>{d.answer ?? "(no answer)"}</b></span>
                      </label>
                    ))}
                  </fieldset>
                )}
                <textarea className="input" rows={3} placeholder="Comment (required when requesting changes)" value={comment} onChange={(e) => setComment(e.target.value)} />
                <div className="flex flex-wrap gap-2">
                  <Button busy={busy === "approve"} disabled={!a.can_approve || !allDeclOk}
                    onClick={() => run("approve", () => api("approvals/approve", { method: "POST", json: { ...decisionBody, declarations_authorized: Object.keys(declOk).filter((k) => declOk[k]) } }), "Approved. Submit through the official link when ready.")}>
                    Approve version {a.version_no}
                  </Button>
                  <Button variant="ghost" busy={busy === "changes"} disabled={!comment.trim()} onClick={() => run("changes", () => api("approvals/request-changes", { method: "POST", json: decisionBody }), "Changes requested. The agents will prepare a new version.")}>Request changes</Button>
                  <Button variant="danger" busy={busy === "reject"} onClick={() => run("reject", () => api("approvals/reject", { method: "POST", json: decisionBody }), "Rejected. It will not be submitted.")}>Reject</Button>
                </div>
                <p className="text-xs muted">Approval applies only to this exact version (hash {a.version_hash?.slice(0, 12)}…). Any change revokes it.</p>
              </div>
            ) : canSubmit ? (
              <div className="space-y-3">
                {awaiting ? (
                  <>
                    <Notice>Open the official application page, submit using the approved documents, then record the outcome here. It is marked submitted only after you confirm.</Notice>
                    <a className="btn w-full" href={awaiting.destination_url ?? a.apply_url} target="_blank" rel="noopener noreferrer nofollow">Open official application page <ExternalLink className="ml-1 h-4 w-4" /></a>
                    <input className="input" placeholder="Confirmation number / reference (optional)" value={confirmRef} onChange={(e) => setConfirmRef(e.target.value)} />
                    <div className="flex flex-wrap gap-2">
                      <Button busy={busy === "confirm"} onClick={() => run("confirm", () => api(`applications/${a.id}/confirm-submission`, { method: "POST", json: { submission_id: awaiting.id, succeeded: true, confirmation_ref: confirmRef || null } }), "Recorded as submitted.")}>I submitted it</Button>
                      <Button variant="ghost" busy={busy === "notsub"} onClick={() => run("notsub", () => api(`applications/${a.id}/confirm-submission`, { method: "POST", json: { submission_id: awaiting.id, succeeded: false, error: "User reported not submitted" } }), "Recorded as not submitted.")}>It did not go through</Button>
                    </div>
                  </>
                ) : (
                  <>
                    <p className="text-sm">Approved version {a.version_no}. Final checks (approval, version, availability, destination, attachments, mandatory fields) run before the package is released.</p>
                    <Button busy={busy === "submit"} onClick={() => run("submit", () => api("applications/submit", { method: "POST", json: { application_id: a.id } }), "Checks passed. Open the official link to submit.")}>Run final checks &amp; release package</Button>
                  </>
                )}
                <Button variant="ghost" busy={busy === "revoke"} onClick={() => run("revoke", () => api("approvals/revoke", { method: "POST", json: { application_id: a.id, reason: "Revoked by user" } }), "Approval revoked.")}>Revoke approval</Button>
              </div>
            ) : (
              <p className="text-sm muted">{human(a.state)}. {a.state === "SUBMITTED" ? "Track progress in the Application Tracker." : "No decision is needed right now."}</p>
            )}
          </Card>

          <Card title="Your employment history (included)">
            <ul className="space-y-1 text-sm">{a.employment.map((e, i) => <li key={i}>{e.title}, {e.company} <span className="muted">({e.start_date ?? "?"} – {e.is_current ? "present" : e.end_date ?? "?"})</span></li>)}</ul>
            <div className="mt-2 text-xs font-medium muted">Qualifications</div>
            <List items={a.qualifications} />
            <dl className="mt-2 grid grid-cols-2 gap-1 text-sm">
              <dt className="muted">Salary expectation</dt><dd>{a.salary_expectation ?? "Not provided"}</dd>
              <dt className="muted">Deadline</dt><dd>{fmtDate(a.job.deadline)}</dd>
              <dt className="muted">Submit via</dt><dd>Official link only</dd>
            </dl>
          </Card>
          <CompanyResearch r={a.company_research} />
          <Card title="Audit trail">
            <ol className="space-y-1 text-xs">
              {a.history.slice().reverse().map((h, i) => (
                <li key={i}><span className="muted">{fmtDate(h.created_at, true)}</span> · {human(h.to_state)} · <span className="muted">{h.actor}</span>{h.reason ? ` — ${h.reason}` : ""}</li>
              ))}
            </ol>
            {!!a.approvals.length && (
              <>
                <div className="mt-2 text-xs font-medium muted">Approval records</div>
                <ul className="text-xs">{a.approvals.map((r) => <li key={r.id}>#{r.id} {r.decision} v{r.version_no} {fmtDate(r.created_at, true)}{r.revoked_at ? " · revoked" : ""}{r.consumed_at ? " · used" : ""}</li>)}</ul>
              </>
            )}
            {!!a.submissions.length && (
              <>
                <div className="mt-2 text-xs font-medium muted">Submission attempts</div>
                <ul className="text-xs">{a.submissions.map((s) => <li key={s.id}>#{s.id} {human(s.status)} {fmtDate(s.attempted_at, true)}{s.confirmation_ref ? ` · ref ${s.confirmation_ref}` : ""}{s.error ? ` · ${s.error}` : ""}</li>)}</ul>
              </>
            )}
          </Card>
          <Link href="/approvals" className="text-sm text-indigo-600">← Back to approval center</Link>
        </div>
      </div>
    </>
  );
}
