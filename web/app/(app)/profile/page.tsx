"use client";

import { useState } from "react";
import Link from "next/link";
import { api, useApi } from "@/lib/api";
import { fmtDate, human } from "@/lib/format";
import { Button, Card, ErrorNote, List, Notice, PageHeader, Spinner } from "@/components/ui";

type Emp = { id: number; company: string; title: string; start_date: string | null; end_date: string | null; is_current: boolean; responsibilities: string[]; achievements: string[]; source: string; verified: boolean };
type Profile = {
  full_name: string | null; headline: string | null; current_title: string | null; current_company: string | null;
  total_experience_years: number | null; location: string | null; summary: string | null; linkedin_url: string | null;
  target_roles: string[]; primary_role: string | null; target_locations: string[]; include_remote: boolean;
  preferred_experience_min: number | null; preferred_experience_max: number | null;
  verification_status: string; verified_at: string | null; conflicts: { message?: string }[] | string[]; missing_details: string[];
  has_linkedin_text: boolean; employment: Emp[];
  education: { id: number; institution: string; degree: string | null; end_year: string | null }[];
  certifications: { id: number; name: string; year: string | null }[]; skills: { id: number; name: string; source: string }[];
};

const FIELDS: [keyof Profile, string][] = [["full_name", "Full name"], ["current_title", "Current title"], ["current_company", "Current company"], ["total_experience_years", "Total experience (years)"], ["location", "Location"], ["primary_role", "Primary target role"], ["linkedin_url", "LinkedIn URL"]];

export default function ProfilePage() {
  const { data: p, error, loading, reload, setData } = useApi<Profile>("profile");
  const [edit, setEdit] = useState<Partial<Profile>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [li, setLi] = useState("");
  const [skill, setSkill] = useState("");

  async function run(fn: () => Promise<unknown>, ok: string) {
    setErr(null); setMsg(null);
    try { const r = await fn(); if (r && typeof r === "object" && "employment" in r) setData(r as Profile); else reload(); setMsg(ok); } catch (e) { setErr((e as Error).message); }
  }
  if (loading && !p) return <Spinner />;
  if (!p) return <ErrorNote error={error} />;
  const val = (k: keyof Profile) => (k in edit ? edit[k] : p[k]) as string | number | null;
  const listVal = (k: "target_roles" | "target_locations") => ((edit[k] ?? p[k]) as string[]).join(", ");
  const conflicts = (p.conflicts ?? []).map((c) => (typeof c === "string" ? c : c.message ?? JSON.stringify(c)));

  return (
    <>
      <PageHeader title="Candidate Profile" subtitle={<>Status: <b>{human(p.verification_status)}</b>{p.verified_at ? ` on ${fmtDate(p.verified_at)}` : ""}. Only verified facts are used in matching and documents.</>}
        actions={<Button onClick={() => run(() => api("profile/verify", { method: "POST" }), "Profile verified. It is now the source of truth.")}>I confirm this profile is accurate</Button>} />
      <div className="mb-3 space-y-2">
        <ErrorNote error={err} />{msg && <Notice tone="good">{msg}</Notice>}
        {!!conflicts.length && <Notice tone="warn"><b>Conflicts to resolve:</b><List items={conflicts} /></Notice>}
        {!!p.missing_details?.length && <Notice><b>Missing details (not assumed):</b><List items={p.missing_details} /></Notice>}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Basics & targets">
          <div className="grid gap-3 md:grid-cols-2">
            {FIELDS.map(([k, label]) => (
              <div key={k}><label className="label" htmlFor={k}>{label}</label>
                <input id={k} className="input" value={val(k) ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></div>
            ))}
            <div className="md:col-span-2"><label className="label" htmlFor="roles">Target roles (comma separated)</label>
              <input id="roles" className="input" value={listVal("target_roles")} onChange={(e) => setEdit({ ...edit, target_roles: e.target.value.split(",").map((x) => x.trim()) })} /></div>
            <div className="md:col-span-2"><label className="label" htmlFor="locs">Target locations (comma separated)</label>
              <input id="locs" className="input" value={listVal("target_locations")} onChange={(e) => setEdit({ ...edit, target_locations: e.target.value.split(",").map((x) => x.trim()) })} /></div>
            <div><label className="label" htmlFor="emin">Preferred experience from</label><input id="emin" type="number" className="input" value={val("preferred_experience_min") ?? ""} onChange={(e) => setEdit({ ...edit, preferred_experience_min: e.target.value === "" ? null : Number(e.target.value) })} /></div>
            <div><label className="label" htmlFor="emax">to (years)</label><input id="emax" type="number" className="input" value={val("preferred_experience_max") ?? ""} onChange={(e) => setEdit({ ...edit, preferred_experience_max: e.target.value === "" ? null : Number(e.target.value) })} /></div>
            <div className="md:col-span-2"><label className="label" htmlFor="sum">Summary</label><textarea id="sum" rows={4} className="input" value={val("summary") ?? ""} onChange={(e) => setEdit({ ...edit, summary: e.target.value })} /></div>
          </div>
          {Object.keys(edit).length > 0 && (
            <div className="mt-3 flex gap-2">
              <Button onClick={() => run(() => api("profile", { method: "PUT", json: { ...edit, total_experience_years: edit.total_experience_years != null && String(edit.total_experience_years) !== "" ? Number(edit.total_experience_years) : undefined, target_roles: edit.target_roles?.filter(Boolean), target_locations: edit.target_locations?.filter(Boolean) } }).then((r) => { setEdit({}); return r; }), "Profile saved. Jobs will be re-scored on the next scan.")}>Save</Button>
              <Button variant="ghost" onClick={() => setEdit({})}>Discard</Button>
            </div>
          )}
        </Card>
        <div className="space-y-4">
          <Card title="Skills">
            <div className="flex flex-wrap gap-1">{p.skills.map((s) => (
              <span key={s.id} className="chip bg-slate-100 dark:bg-slate-800">{s.name}
                <button aria-label={`Remove ${s.name}`} className="ml-1 muted" onClick={() => run(() => api(`profile/skills/${s.id}`, { method: "DELETE" }), "Removed.")}>×</button></span>
            ))}</div>
            <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (skill.trim()) run(() => api("skills", { method: "POST", json: { name: skill.trim() } }).then(() => setSkill("")), "Skill added."); }}>
              <input className="input" placeholder="Add a skill you really have" value={skill} onChange={(e) => setSkill(e.target.value)} aria-label="New skill" /><Button type="submit" variant="ghost">Add</Button>
            </form>
          </Card>
          <Card title="Certifications & education">
            <List items={p.certifications.map((c) => `${c.name}${c.year ? ` (${c.year})` : ""}`)} empty="No certifications recorded." />
            <div className="mt-2"><List items={p.education.map((e) => `${e.degree ?? ""} ${e.institution}${e.end_year ? ` (${e.end_year})` : ""}`.trim())} empty="No education recorded." /></div>
          </Card>
          <Card title="LinkedIn (user-provided)">
            <p className="mb-2 text-xs muted">Paste your profile text or the text of LinkedIn&apos;s “Save to PDF” export. Your LinkedIn password is never requested and LinkedIn is never scraped.</p>
            <textarea className="input" rows={4} value={li} onChange={(e) => setLi(e.target.value)} placeholder={p.has_linkedin_text ? "Saved. Paste again to update." : "Paste LinkedIn profile text"} />
            <Button variant="ghost" disabled={li.trim().length < 50} onClick={() => run(() => api("profile/linkedin", { method: "POST", json: { linkedin_text: li } }).then(() => setLi("")), "Saved; the LinkedIn review is being generated (see Reports).")}>Analyse LinkedIn profile</Button>
          </Card>
        </div>
      </div>
      <Card title="Employment history" className="mt-4">
        <div className="space-y-4">
          {p.employment.map((e) => (
            <div key={e.id} className="border-b border-slate-100 pb-3 last:border-0 dark:border-slate-800">
              <div className="flex flex-wrap items-center gap-2"><span className="font-medium">{e.title}</span><span className="muted">· {e.company} · {e.start_date ?? "?"} – {e.is_current ? "present" : e.end_date ?? "?"}</span>
                <span className="chip bg-slate-100 dark:bg-slate-800">{e.verified ? "verified" : "unverified"} · {e.source}</span></div>
              <List items={[...e.responsibilities, ...e.achievements]} />
            </div>
          ))}
          {!p.employment.length && <p className="text-sm muted">No work history yet. <Link href="/studio" className="text-indigo-600 underline">Upload your resume in the Studio</Link> and your roles, skills and certifications will be extracted here for you to verify.</p>}
        </div>
      </Card>
    </>
  );
}
