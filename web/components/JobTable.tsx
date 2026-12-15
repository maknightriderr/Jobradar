"use client";

import Link from "next/link";
import { ShieldAlert } from "lucide-react";
import type { JobRow } from "@/lib/types";
import { experience, fmtDate, human } from "@/lib/format";
import { ScoreBadge, StateBadge, Table } from "./ui";

export function JobTable({ jobs }: { jobs: JobRow[] }) {
  return (
    <Table head={["Job title", "Company", "Location", "Experience", "Salary", "Match", "Posted", "Source", "Status", ""]} empty={!jobs.length}>
      {jobs.map((j) => (
        <tr key={j.id} className="align-top hover:bg-slate-50 dark:hover:bg-slate-900">
          <td className="px-3 py-2">
            <Link href={`/jobs/${j.id}`} className="font-medium hover:text-indigo-600">{j.title}</Link>
            {j.injection_flags?.length > 0 && <span title="This listing contains text aimed at AI systems; it was scored by rules only"><ShieldAlert className="ml-1 inline h-3.5 w-3.5 text-amber-600" aria-label="Suspicious listing" /></span>}
            <div className="text-xs muted">{human(j.work_arrangement)}</div>
          </td>
          <td className="px-3 py-2">{j.company_name}</td>
          <td className="px-3 py-2">{j.location ?? "—"}</td>
          <td className="px-3 py-2 whitespace-nowrap">{experience(j.experience_min, j.experience_max)}</td>
          <td className="px-3 py-2">{j.salary_text ?? <span className="muted">Not stated</span>}</td>
          <td className="px-3 py-2"><ScoreBadge score={j.match?.score} />
            {j.match?.why_not && <div className="mt-1 max-w-[14rem] text-xs muted" title={j.match.why_not}>Why not: {j.match.why_not}</div>}</td>
          <td className="px-3 py-2 whitespace-nowrap">{fmtDate(j.posted_at ?? j.first_seen_at)}</td>
          <td className="px-3 py-2 text-xs">{j.source}{j.publisher ? ` · ${j.publisher}` : ""}</td>
          <td className="px-3 py-2">{j.application ? <StateBadge state={j.application.state} /> : <span className="text-xs muted">{human(j.status)}</span>}</td>
          <td className="px-3 py-2 whitespace-nowrap">
            <Link href={`/jobs/${j.id}`} className="text-indigo-600 hover:underline">Review</Link>
            {" · "}
            <a href={j.url} target="_blank" rel="noopener noreferrer nofollow" className="hover:underline">Listing ↗</a>
          </td>
        </tr>
      ))}
    </Table>
  );
}
