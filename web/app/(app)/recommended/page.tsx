"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { useApi } from "@/lib/api";
import type { JobRow, Page } from "@/lib/types";
import { JobTable } from "@/components/JobTable";
import { ErrorNote, PageHeader, Spinner } from "@/components/ui";

function Recommended() {
  const min = Number(useSearchParams().get("min") ?? 80);
  const { data: settings } = useApi<{ match_threshold: number }>("settings");
  const threshold = settings?.match_threshold ?? 80;
  const { data, error, loading } = useApi<Page<JobRow>>(`jobs/matching?min_score=${Math.max(min, 0)}&limit=100`);
  return (
    <>
      <PageHeader title="Recommended Jobs" subtitle={`Jobs scoring ${min}% or more against your verified profile. Jobs at or above your ${threshold}% threshold are prepared automatically and sent to your approval queue.`} />
      <ErrorNote error={error} />
      {loading && !data ? <Spinner /> : <JobTable jobs={data?.items ?? []} />}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<Spinner />}><Recommended /></Suspense>;
}
