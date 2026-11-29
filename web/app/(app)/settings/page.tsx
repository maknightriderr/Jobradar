import { getProfile } from "@/lib/db";
import { PreferencesForm, RescoreButton, ResumeForm } from "@/components/SettingsForms";

export default async function SettingsPage() {
  const p = await getProfile();
  const hasResume = p.resume_text.trim().length > 0;

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold">Resume & settings</h1>

      <section className="card space-y-4">
        <h2 className="font-semibold">Your resume</h2>
        {hasResume && (
          <div className="space-y-2 rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-950">
            {p.headline && <p className="font-medium">{p.headline}</p>}
            {p.years_exp != null && <p className="muted">{Number(p.years_exp)} years experience</p>}
            <div className="flex flex-wrap gap-1.5">
              {p.skills.map((s) => (
                <span key={s} className="chip bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-300">
                  {s}
                </span>
              ))}
            </div>
            {p.search_keywords.length > 0 && <p className="muted">Suggested searches: {p.search_keywords.join(", ")}</p>}
            <p className="text-xs muted">Updated {new Date(p.updated_at).toLocaleString("en-IN")}</p>
          </div>
        )}
        <ResumeForm hasResume={hasResume} />
        {hasResume && <RescoreButton />}
      </section>

      <section className="card space-y-4">
        <h2 className="font-semibold">Search preferences</h2>
        <PreferencesForm
          p={{
            target_roles: p.target_roles,
            locations: p.locations,
            include_remote: p.include_remote,
            min_score: p.min_score,
            alert_score: p.alert_score,
          }}
        />
      </section>
    </div>
  );
}
