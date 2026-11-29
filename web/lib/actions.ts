"use server";

import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { createHash } from "node:crypto";
import { sql } from "@/lib/db";
import { STATUSES, type Status } from "@/lib/types";
import { AUTH_COOKIE, authToken, expectedToken } from "@/lib/auth";
import { llmJson, RESUME_SYSTEM, type ResumeProfile } from "@/lib/llm";

export type FormState = { ok: boolean; message: string } | null;

export async function login(_: FormState, form: FormData): Promise<FormState> {
  const expected = await expectedToken();
  const token = await authToken(String(form.get("password") ?? ""));
  if (!expected || token !== expected) return { ok: false, message: "Wrong password" };
  (await cookies()).set(AUTH_COOKIE, token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    maxAge: 60 * 60 * 24 * 90,
    path: "/",
  });
  redirect("/");
}

export async function logout() {
  (await cookies()).delete(AUTH_COOKIE);
  redirect("/login");
}

const list = (v: FormDataEntryValue | null) =>
  String(v ?? "")
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 10);

async function fileToText(file: File): Promise<string> {
  const buf = Buffer.from(await file.arrayBuffer());
  const name = file.name.toLowerCase();
  if (name.endsWith(".pdf")) {
    const { extractText } = await import("unpdf");
    const { text } = await extractText(new Uint8Array(buf), { mergePages: true });
    return text;
  }
  if (name.endsWith(".docx")) {
    const mammoth = await import("mammoth");
    return (await mammoth.extractRawText({ buffer: buf })).value;
  }
  if (name.endsWith(".txt") || name.endsWith(".md")) return buf.toString("utf8");
  throw new Error("Upload a PDF, DOCX or TXT file");
}

export async function uploadResume(_: FormState, form: FormData): Promise<FormState> {
  try {
    const file = form.get("file");
    let text = String(form.get("text") ?? "").trim();
    if (file instanceof File && file.size > 0) {
      if (file.size > 4 * 1024 * 1024) return { ok: false, message: "File too large (max 4 MB)" };
      text = (await fileToText(file)).trim();
    }
    text = text.replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n").slice(0, 20000);
    if (text.length < 200) {
      return { ok: false, message: "Couldn't read enough text. If your PDF is a scanned image, paste the text instead." };
    }

    const p = await llmJson<ResumeProfile>(RESUME_SYSTEM, text);
    const skills = (p.skills ?? []).map(String).filter(Boolean).slice(0, 30);
    const keywords = (p.search_keywords ?? []).map(String).filter(Boolean).slice(0, 5);
    const years = typeof p.years_exp === "number" ? p.years_exp : null;
    const hash = createHash("sha256").update(text).digest("hex").slice(0, 32);

    await sql`
      update profile set
        resume_text = ${text}, resume_hash = ${hash}, skills = ${skills}, years_exp = ${years},
        headline = ${p.headline ?? null}, search_keywords = ${keywords},
        target_roles = case when cardinality(target_roles) = 0 then ${keywords.slice(0, 3)}::text[] else target_roles end,
        updated_at = now()
      where id = 1`;
    revalidatePath("/", "layout");
    return { ok: true, message: `Resume analysed: ${skills.length} skills found. New jobs will be scored on the next run.` };
  } catch (e) {
    return { ok: false, message: e instanceof Error ? e.message : "Upload failed" };
  }
}

export async function saveSettings(_: FormState, form: FormData): Promise<FormState> {
  const clamp = (v: FormDataEntryValue | null, d: number) => Math.max(0, Math.min(100, Number(v) || d));
  await sql`
    update profile set
      target_roles = ${list(form.get("target_roles"))},
      locations = ${list(form.get("locations"))},
      include_remote = ${form.get("include_remote") === "on"},
      min_score = ${clamp(form.get("min_score"), 60)},
      alert_score = ${clamp(form.get("alert_score"), 80)},
      updated_at = now()
    where id = 1`;
  revalidatePath("/", "layout");
  return { ok: true, message: "Settings saved" };
}

export async function rescoreRecent(): Promise<FormState> {
  const rows = await sql`delete from matches where not notified and created_at > now() - interval '3 days' returning job_id`;
  revalidatePath("/", "layout");
  return { ok: true, message: `${rows.length} recent matches cleared; they'll be re-scored on the next run.` };
}

export async function setStatus(jobId: string, status: Status | "") {
  if (status === "") {
    await sql`delete from applications where job_id = ${jobId}`;
  } else if (STATUSES.includes(status)) {
    await sql`
      insert into applications (job_id, status) values (${jobId}, ${status})
      on conflict (job_id) do update set status = excluded.status, updated_at = now()`;
  }
  revalidatePath("/", "layout");
}

export async function saveNotes(jobId: string, form: FormData) {
  const notes = String(form.get("notes") ?? "").slice(0, 5000);
  await sql`
    insert into applications (job_id, status, notes) values (${jobId}, 'Saved', ${notes})
    on conflict (job_id) do update set notes = excluded.notes, updated_at = now()`;
  revalidatePath(`/jobs/${jobId}`);
}
