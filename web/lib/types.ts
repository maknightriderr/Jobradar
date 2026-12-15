export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export type Match = { id: number; score: number; classification: string; qualifies: boolean; method: string; why_not?: string | null };

export type JobRow = {
  id: number;
  title: string;
  company_name: string;
  location: string | null;
  work_arrangement: string;
  experience_min: number | null;
  experience_max: number | null;
  salary_text: string | null;
  posted_at: string | null;
  first_seen_at: string;
  url: string;
  status: string;
  source: string | null;
  publisher: string | null;
  injection_flags: string[];
  match: Match | null;
  application: { id: number; state: string; tracking_status: string | null } | null;
};

export type Category = {
  label: string;
  weight: number;
  score: number;
  rule_score: number;
  llm_score: number | null;
  weighted: number;
  evidence: string[];
  gaps: string[];
};

export type MatchDetail = {
  id: number;
  overall_score: number;
  classification: string;
  qualifies: boolean;
  threshold: number;
  method: string;
  category_scores: Record<string, Category>;
  relevant_skills: string[];
  missing_skills: string[];
  mandatory_gaps: string[];
  preferred_gaps: string[];
  matching_experience: string[];
  explanation: string;
  recommendation: string;
  validation: Record<string, unknown>;
};

export type AppSummary = {
  id: number;
  state: string;
  version_no: number;
  version_hash: string | null;
  tracking_status: string | null;
  submitted_at: string | null;
  updated_at: string;
  job: { id: number; title: string; company: string; location: string | null; url?: string; deadline: string | null };
  score: number | null;
  classification: string | null;
};

export type Doc = { id: number; kind: string; content_text: string; file_name: string; is_draft: boolean; version_no: number };
export type Answer = {
  id: number;
  field_key: string;
  question: string;
  answer: string | null;
  source: string;
  mandatory: boolean;
  requires_user_input: boolean;
  is_declaration: boolean;
};
export type Submission = {
  id: number;
  status: string;
  method: string;
  destination_url: string | null;
  confirmation_ref: string | null;
  error: string | null;
  attempted_at: string;
  checks: Record<string, string>;
};

export type AgentTask = {
  id: number;
  agent_key: string;
  status: string;
  attempts: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  cost_usd: number | null;
  run_id: string | null;
  parent_task_id: number | null;
  job_id: number | null;
  application_id: number | null;
  output?: Record<string, unknown> | null;
  input?: Record<string, unknown> | null;
};
