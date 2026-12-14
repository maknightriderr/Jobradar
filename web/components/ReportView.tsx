"use client";

import { human } from "@/lib/format";

/** Renders any structured report (scan summaries, weekly reports, interview prep) as readable sections. */
export function ReportView({ content }: { content: Record<string, unknown> }) {
  return (
    <div className="space-y-3 text-sm">
      {Object.entries(content).filter(([k]) => !["application_id", "user_id"].includes(k)).map(([k, v]) => (
        <section key={k}>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide muted">{human(k)}</h3>
          <Value v={v} />
        </section>
      ))}
    </div>
  );
}

function Value({ v }: { v: unknown }) {
  if (v == null || v === "") return <span className="muted">—</span>;
  if (Array.isArray(v)) {
    if (!v.length) return <span className="muted">None</span>;
    return <ul className="list-disc space-y-1 pl-5">{v.map((x, i) => <li key={i}><Value v={x} /></li>)}</ul>;
  }
  if (typeof v === "object") {
    return (
      <dl className="grid grid-cols-[minmax(8rem,max-content)_1fr] gap-x-3 gap-y-1">
        {Object.entries(v as Record<string, unknown>).map(([k, x]) => (
          <div key={k} className="contents"><dt className="muted">{human(k)}</dt><dd><Value v={x} /></dd></div>
        ))}
      </dl>
    );
  }
  return <span className="whitespace-pre-wrap">{String(v)}</span>;
}
