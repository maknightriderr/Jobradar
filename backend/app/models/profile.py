from datetime import datetime

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def _now():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    # owner: full control incl. approvals. viewer: read-only (cannot approve or submit).
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default="owner")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CandidateProfile(Base):
    """The verified candidate profile: the single source of truth for every agent."""

    __tablename__ = "candidate_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200))
    headline: Mapped[str | None] = mapped_column(Text)
    current_title: Mapped[str | None] = mapped_column(String(200))
    current_company: Mapped[str | None] = mapped_column(String(200))
    total_experience_years: Mapped[float | None] = mapped_column(Numeric(4, 1))
    location: Mapped[str | None] = mapped_column(String(200))
    summary: Mapped[str | None] = mapped_column(Text)
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    linkedin_text: Mapped[str | None] = mapped_column(Text)
    target_roles: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    primary_role: Mapped[str | None] = mapped_column(String(200))
    target_locations: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    include_remote: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    preferred_experience_min: Mapped[int | None] = mapped_column(Integer)
    preferred_experience_max: Mapped[int | None] = mapped_column(Integer)
    # unverified -> the user has not confirmed the extracted data yet; verified -> confirmed.
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unverified")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    conflicts: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    missing_details: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now(), nullable=False)

    employment: Mapped[list["EmploymentHistory"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", order_by="EmploymentHistory.sort_order")
    education: Mapped[list["Education"]] = relationship(cascade="all, delete-orphan")
    certifications: Mapped[list["Certification"]] = relationship(cascade="all, delete-orphan")
    skills: Mapped[list["Skill"]] = relationship(cascade="all, delete-orphan")


class EmploymentHistory(Base):
    __tablename__ = "employment_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False,
                                            index=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Dates are kept as written ("2019-04", "2019") so nothing more precise than the source is invented.
    start_date: Mapped[str | None] = mapped_column(String(20))
    end_date: Mapped[str | None] = mapped_column(String(20))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    location: Mapped[str | None] = mapped_column(String(200))
    client: Mapped[str | None] = mapped_column(String(200))
    responsibilities: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    achievements: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    source: Mapped[str] = mapped_column(String(30), nullable=False, server_default="resume")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    profile: Mapped[CandidateProfile] = relationship(back_populates="employment")


class Education(Base):
    __tablename__ = "education"
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False,
                                            index=True)
    institution: Mapped[str] = mapped_column(String(300), nullable=False)
    degree: Mapped[str | None] = mapped_column(String(200))
    field_of_study: Mapped[str | None] = mapped_column(String(200))
    start_year: Mapped[str | None] = mapped_column(String(10))
    end_year: Mapped[str | None] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(30), nullable=False, server_default="resume")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class Certification(Base):
    __tablename__ = "certifications"
    __table_args__ = (Index("uq_cert_profile_name", "profile_id", text("lower(name)"), unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(200))
    year: Mapped[str | None] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(30), nullable=False, server_default="resume")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (Index("uq_skill_profile_name", "profile_id", text("lower(name)"), unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(60))
    evidence: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), nullable=False, server_default="resume")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class Resume(Base):
    __tablename__ = "resumes"
    __table_args__ = (
        # Exactly one original and one approved master per user.
        Index("uq_resume_master_kind", "user_id", "kind", unique=True,
              postgresql_where=text("kind in ('original_master','approved_master')")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # original_master (never modified) | approved_master (changes only via approval)
    # | role_variant (Customer PM, IT PM, ...) | job_draft (per vacancy, always labelled DRAFT)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    role_family: Mapped[str | None] = mapped_column(String(60))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    current_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("resume_versions.id", ondelete="SET NULL", use_alter=True, name="fk_resume_current_version"))
    created_at: Mapped[datetime] = _now()


class ResumeVersion(Base):
    __tablename__ = "resume_versions"
    __table_args__ = (UniqueConstraint("resume_id", "version_no"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_json: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str | None] = mapped_column(String(300))
    file_mime: Mapped[str | None] = mapped_column(String(100))
    file_bytes: Mapped[bytes | None] = mapped_column()
    created_by: Mapped[str] = mapped_column(String(40), nullable=False)  # user | agent:<key>
    is_draft: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    change_summary: Mapped[str | None] = mapped_column(Text)
    parent_version_id: Mapped[int | None] = mapped_column(ForeignKey("resume_versions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()


class ResumeRecommendation(Base):
    __tablename__ = "resume_recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_version_id: Mapped[int] = mapped_column(ForeignKey("resume_versions.id", ondelete="CASCADE"),
                                                   nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    section: Mapped[str] = mapped_column(String(60), nullable=False)
    existing_text: Mapped[str | None] = mapped_column(Text)
    recommended_text: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    market_requirement: Mapped[str | None] = mapped_column(Text)
    supporting_job_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    supporting_job_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    expected_benefit: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), nullable=False)  # High | Medium | Low
    confidence: Mapped[str] = mapped_column(String(10), nullable=False)  # High | Medium | Low
    evidence: Mapped[str | None] = mapped_column(Text)
    # pending | needs_user_input | approved | rejected | edited | superseded
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    question_for_user: Mapped[str | None] = mapped_column(Text)
    user_response: Mapped[str | None] = mapped_column(Text)
    user_edit_text: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_version_id: Mapped[int | None] = mapped_column(ForeignKey("resume_versions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()
    __table_args__ = (
        Index("uq_resume_rec_open", "user_id", "fingerprint", unique=True,
              postgresql_where=text("status in ('pending','needs_user_input')")),
    )
