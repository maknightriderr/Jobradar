"use client";

import { useActionState } from "react";
import { rescoreRecent, saveSettings, uploadResume, type FormState } from "@/lib/actions";

function Message({ state }: { state: FormState }) {
  if (!state) return null;
  return <p className={`text-sm ${state.ok ? "text-emerald-600" : "text-red-600"}`}>{state.message}</p>;
}

export function ResumeForm({ hasResume }: { hasResume: boolean }) {
  const [state, action, pending] = useActionState(uploadResume, null);
  return (
    <form action={action} className="space-y-3">
      <div>
        <label className="label" htmlFor="file">
          Upload resume (PDF, DOCX or TXT)
        </label>
        <input id="file" name="file" type="file" accept=".pdf,.docx,.txt,.md" className="input" />
      </div>
      <details>
        <summary className="cursor-pointer text-sm muted">…or paste resume text</summary>
        <textarea name="text" rows={8} className="input mt-2" placeholder="Paste your full resume here" />
      </details>
      <button className="btn" disabled={pending}>
        {pending ? "Analysing with AI…" : hasResume ? "Replace resume" : "Upload & analyse"}
      </button>
      <Message state={state} />
    </form>
  );
}

type Prefs = {
  target_roles: string[];
  locations: string[];
  include_remote: boolean;
  min_score: number;
  alert_score: number;
};

export function PreferencesForm({ p }: { p: Prefs }) {
  const [state, action, pending] = useActionState(saveSettings, null);
  return (
    <form action={action} className="grid gap-4 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <label className="label" htmlFor="target_roles">
          Target roles (comma separated, max 3 searched per run)
        </label>
        <input id="target_roles" name="target_roles" defaultValue={p.target_roles.join(", ")} className="input" placeholder="Python Developer, Backend Engineer" />
      </div>
      <div className="sm:col-span-2">
        <label className="label" htmlFor="locations">
          Locations (comma separated, first 2 searched)
        </label>
        <input id="locations" name="locations" defaultValue={p.locations.join(", ")} className="input" placeholder="Bengaluru, Pune" />
      </div>
      <label className="flex items-center gap-2 text-sm sm:col-span-2">
        <input type="checkbox" name="include_remote" defaultChecked={p.include_remote} /> Include remote jobs
      </label>
      <div>
        <label className="label" htmlFor="min_score">
          Minimum score to show / email
        </label>
        <input id="min_score" name="min_score" type="number" min={0} max={100} defaultValue={p.min_score} className="input" />
      </div>
      <div>
        <label className="label" htmlFor="alert_score">
          Instant Telegram alert at score
        </label>
        <input id="alert_score" name="alert_score" type="number" min={0} max={100} defaultValue={p.alert_score} className="input" />
      </div>
      <div className="flex items-center gap-3 sm:col-span-2">
        <button className="btn" disabled={pending}>
          {pending ? "Saving…" : "Save settings"}
        </button>
        <Message state={state} />
      </div>
    </form>
  );
}

export function RescoreButton() {
  const [state, action, pending] = useActionState(rescoreRecent, null);
  return (
    <form action={action} className="flex flex-wrap items-center gap-3">
      <button className="btn-ghost" disabled={pending}>
        Re-score last 3 days with current resume
      </button>
      <Message state={state} />
    </form>
  );
}
