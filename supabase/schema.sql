-- Run once in Supabase: SQL Editor -> New query -> paste -> Run
create extension if not exists vector;

create table if not exists profile (
  id              int primary key default 1 check (id = 1),
  resume_text     text not null default '',
  resume_hash     text,
  skills          text[] not null default '{}',
  years_exp       numeric,
  headline        text,
  search_keywords text[] not null default '{}',
  target_roles    text[] not null default '{}',
  locations       text[] not null default '{}',
  include_remote  boolean not null default true,
  min_score       int not null default 60,
  alert_score     int not null default 80,
  embedding       vector(384),
  embedded_hash   text,
  updated_at      timestamptz not null default now()
);
insert into profile (id) values (1) on conflict do nothing;

create table if not exists jobs (
  id          bigserial primary key,
  hash        text not null unique,
  source      text not null,
  source_id   text,
  title       text not null,
  company     text,
  location    text,
  is_remote   boolean not null default false,
  url         text not null,
  description text not null default '',
  salary      text,
  posted_at   timestamptz,
  fetched_at  timestamptz not null default now(),
  embedding   vector(384)
);
create index if not exists jobs_posted_idx on jobs (posted_at desc);
create index if not exists jobs_fetched_idx on jobs (fetched_at desc);

create table if not exists matches (
  job_id         bigint primary key references jobs(id) on delete cascade,
  similarity     real,
  score          int not null,
  verdict        text not null check (verdict in ('Apply', 'Maybe', 'Skip')),
  matched_skills text[] not null default '{}',
  missing_skills text[] not null default '{}',
  why_fit        text,
  resume_tips    text[] not null default '{}',
  notified       boolean not null default false,
  created_at     timestamptz not null default now()
);
create index if not exists matches_created_idx on matches (created_at desc);
create index if not exists matches_score_idx on matches (score desc);

create table if not exists applications (
  job_id     bigint primary key references jobs(id) on delete cascade,
  status     text not null check (status in ('Saved', 'Applied', 'Interview', 'Offer', 'Rejected')),
  notes      text,
  updated_at timestamptz not null default now()
);

-- Housekeeping: drop unmatched jobs older than 30 days to stay under the free 500 MB.
create or replace function prune_old_jobs() returns void language sql as $$
  delete from jobs j
  where j.fetched_at < now() - interval '30 days'
    and not exists (select 1 from applications a where a.job_id = j.id);
$$;

-- Server-side access only (worker + Vercel use DATABASE_URL); block the public anon API.
alter table profile enable row level security;
alter table jobs enable row level security;
alter table matches enable row level security;
alter table applications enable row level security;
