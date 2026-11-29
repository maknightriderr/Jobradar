"use client";

import { useTransition } from "react";
import { setStatus } from "@/lib/actions";
import { STATUSES, type Status } from "@/lib/types";

export function StatusSelect({ jobId, status }: { jobId: string; status: Status | null }) {
  const [pending, start] = useTransition();
  return (
    <select
      aria-label="Application status"
      className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-950"
      defaultValue={status ?? ""}
      disabled={pending}
      onChange={(e) => start(() => setStatus(jobId, e.target.value as Status | ""))}
    >
      <option value="">Track…</option>
      {STATUSES.map((s) => (
        <option key={s} value={s}>
          {s}
        </option>
      ))}
    </select>
  );
}
