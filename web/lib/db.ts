import postgres from "postgres";
import type { Status } from "./types";

const globalForDb = globalThis as unknown as { sql?: postgres.Sql };

// prepare:false keeps it compatible with Supabase's transaction pooler (port 6543) on serverless.
export const sql =
  globalForDb.sql ??
  postgres(process.env.DATABASE_URL ?? "", { prepare: false, max: 3, idle_timeout: 20 });

if (process.env.NODE_ENV !== "production") globalForDb.sql = sql;

export type Profile = {
  resume_text: string;
  skills: string[];
  years_exp: string | null;
  headline: string | null;
  search_keywords: string[];
  target_roles: string[];
  locations: string[];
  include_remote: boolean;
  min_score: number;
  alert_score: number;
  updated_at: Date;
};

export type MatchRow = {
  job_id: string;
  title: string;
  company: string | null;
  location: string | null;
  is_remote: boolean;
  url: string;
  source: string;
  salary: string | null;
  posted_at: Date | null;
  fetched_at: Date;
  score: number;
  verdict: "Apply" | "Maybe" | "Skip";
  why_fit: string | null;
  matched_skills: string[];
  missing_skills: string[];
  resume_tips: string[];
  created_at: Date;
  status: Status | null;
};

export async function getProfile(): Promise<Profile> {
  const [p] = await sql<Profile[]>`select * from profile where id = 1`;
  return p;
}
