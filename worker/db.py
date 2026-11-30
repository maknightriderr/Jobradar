from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

import config
from adapters import Job


def connect() -> psycopg.Connection:
    # prepare_threshold=None keeps it compatible with Supabase's transaction pooler (port 6543).
    conn = psycopg.connect(config.DATABASE_URL, row_factory=dict_row, prepare_threshold=None, autocommit=True)
    register_vector(conn)
    return conn


def get_profile(conn) -> dict:
    return conn.execute("select * from profile where id = 1").fetchone()


def save_profile_embedding(conn, embedding: list[float], resume_hash: str) -> None:
    conn.execute(
        "update profile set embedding = %s, embedded_hash = %s where id = 1",
        (np.array(embedding), resume_hash),
    )


def insert_jobs(conn, jobs: list[Job]) -> int:
    inserted = 0
    with conn.cursor() as cur:
        for j in jobs:
            cur.execute(
                """insert into jobs (hash, source, source_id, title, company, location, is_remote,
                                     url, description, salary, posted_at)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (hash) do nothing""",
                (j.hash, j.source, j.source_id, j.title, j.company, j.location, j.is_remote,
                 j.url, j.description, j.salary, j.posted_at),
            )
            inserted += cur.rowcount
    return inserted


def jobs_missing_embedding(conn, limit: int = 500) -> list[dict]:
    return conn.execute(
        "select id, title, company, description from jobs where embedding is null order by fetched_at desc limit %s",
        (limit,),
    ).fetchall()


def save_job_embeddings(conn, rows: list[tuple[int, list[float]]]) -> None:
    with conn.cursor() as cur:
        for job_id, emb in rows:
            cur.execute("update jobs set embedding = %s where id = %s", (np.array(emb), job_id))


def unmatched_candidates(conn, max_age_hours: int, limit: int = 300) -> list[dict]:
    """Recent jobs not yet scored, ranked by vector similarity to the resume."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    return conn.execute(
        """select j.*, 1 - (j.embedding <=> p.embedding) as similarity
           from jobs j cross join profile p
           where p.id = 1 and j.embedding is not null and p.embedding is not null
             and coalesce(j.posted_at, j.fetched_at) >= %s
             and not exists (select 1 from matches m where m.job_id = j.id)
           order by j.embedding <=> p.embedding
           limit %s""",
        (cutoff, limit),
    ).fetchall()


def save_match(conn, job_id: int, similarity: float, result: dict) -> None:
    conn.execute(
        """insert into matches (job_id, similarity, score, verdict, matched_skills, missing_skills, why_fit, resume_tips)
           values (%s, %s, %s, %s, %s, %s, %s, %s)
           on conflict (job_id) do update set
             similarity = excluded.similarity, score = excluded.score, verdict = excluded.verdict,
             matched_skills = excluded.matched_skills, missing_skills = excluded.missing_skills,
             why_fit = excluded.why_fit, resume_tips = excluded.resume_tips""",
        (job_id, similarity, result["score"], result["verdict"], result["matched_skills"],
         result["missing_skills"], result["why_fit"], result["resume_tips"]),
    )


def pending_alerts(conn, alert_score: int) -> list[dict]:
    return conn.execute(
        """select m.*, j.title, j.company, j.location, j.url, j.source
           from matches m join jobs j on j.id = m.job_id
           where not m.notified and m.score >= %s
           order by m.score desc""",
        (alert_score,),
    ).fetchall()


def mark_notified(conn, job_ids: list[int]) -> None:
    if job_ids:
        conn.execute("update matches set notified = true where job_id = any(%s)", (job_ids,))


def digest_matches(conn, min_score: int, hours: int = 24) -> list[dict]:
    return conn.execute(
        """select m.*, j.title, j.company, j.location, j.url, j.source, j.salary, j.posted_at
           from matches m join jobs j on j.id = m.job_id
           where m.created_at >= now() - make_interval(hours => %s) and m.score >= %s
           order by m.score desc limit 25""",
        (hours, min_score),
    ).fetchall()


def top_missing_skills(conn, days: int = 30, limit: int = 8) -> list[dict]:
    return conn.execute(
        """select lower(s) as skill, count(*) as n
           from matches m, unnest(m.missing_skills) s
           where m.created_at >= now() - make_interval(days => %s) and m.score >= 40
           group by lower(s) order by n desc limit %s""",
        (days, limit),
    ).fetchall()


def prune(conn) -> None:
    conn.execute("select prune_old_jobs()")


def untracked_job_locations(conn) -> list[dict]:
    return conn.execute(
        """select j.id, j.location, j.is_remote from jobs j
           where not exists (select 1 from applications a where a.job_id = j.id)"""
    ).fetchall()


def delete_jobs(conn, ids: list[int]) -> int:
    if not ids:
        return 0
    return conn.execute("delete from jobs where id = any(%s)", (ids,)).rowcount


def ensure_runs_table(conn) -> None:
    conn.execute(
        """create table if not exists runs (
             id bigserial primary key,
             started_at timestamptz not null,
             finished_at timestamptz not null default now(),
             status text not null,
             fetched int not null default 0,
             new_jobs int not null default 0,
             dropped_country int not null default 0,
             shortlisted int not null default 0,
             scored int not null default 0,
             alerts int not null default 0,
             message text)"""
    )
    conn.execute("alter table runs enable row level security")


def record_run(conn, s) -> None:
    conn.execute(
        """insert into runs (started_at, status, fetched, new_jobs, dropped_country, shortlisted, scored, alerts, message)
           values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (s.started_at, s.status, s.fetched, s.new_jobs, s.dropped_country, s.shortlisted, s.scored, s.alerts,
         s.message or None),
    )
    conn.execute("delete from runs where started_at < now() - interval '60 days'")
