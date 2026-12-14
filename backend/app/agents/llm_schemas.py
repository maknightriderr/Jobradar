"""Structured outputs requested from the LLM. All fields are required (nullable where optional) so the
schemas are valid for OpenAI strict Structured Outputs."""

from pydantic import BaseModel, Field


class ExtractedJob(BaseModel):
    company: str
    title: str
    client: str | None
    start_date: str | None = Field(description="As written, e.g. '2019-04' or '2019'; null if absent")
    end_date: str | None
    is_current: bool
    location: str | None
    responsibilities: list[str]
    achievements: list[str] = Field(description="Only achievements explicitly written in the resume")


class ExtractedEducation(BaseModel):
    institution: str
    degree: str | None
    field_of_study: str | None
    end_year: str | None


class ExtractedCert(BaseModel):
    name: str
    issuer: str | None
    year: str | None


class ExtractedSkill(BaseModel):
    name: str
    category: str = Field(description="delivery | stakeholder | domain | leadership | tool | method | other")
    evidence: str = Field(description="Short quote from the resume showing the skill")


class ProfileExtraction(BaseModel):
    full_name: str | None
    headline: str | None
    current_title: str | None
    current_company: str | None
    total_experience_years: float | None = Field(description="Only if stated or computable from dates")
    location: str | None
    summary: str | None
    employment: list[ExtractedJob]
    education: list[ExtractedEducation]
    certifications: list[ExtractedCert]
    skills: list[ExtractedSkill]
    missing_details: list[str] = Field(description="Important details absent from the resume")
    conflicts: list[str] = Field(description="Inconsistencies found inside the resume")


class CategoryAssessment(BaseModel):
    category: str = Field(description="experience | role | project_delivery | customer_stakeholder | domain | "
                                      "leadership | certifications")
    score: int = Field(description="0-100")
    evidence: list[str]
    gaps: list[str]


class MatchAssessment(BaseModel):
    categories: list[CategoryAssessment]
    requirements: list[str] = Field(description="Key skills/qualifications the job asks for, short phrases")
    mandatory_gaps: list[str] = Field(description="Explicitly mandatory requirements the candidate lacks")
    preferred_gaps: list[str]
    relevant_skills: list[str]
    missing_skills: list[str]
    matching_experience: list[str]
    explanation: str


class ResearchFinding(BaseModel):
    topic: str = Field(description="background | business_model | industry_position | financials | "
                                   "recent_developments | reputation | culture | career_growth | salary | leadership")
    claim: str
    kind: str = Field(description="fact | opinion | estimate")
    source_index: int | None = Field(description="Index into the provided sources list, null if none")
    confidence: str = Field(description="High | Medium | Low")


class CompanyResearchOut(BaseModel):
    summary: str
    findings: list[ResearchFinding]


class GapItem(BaseModel):
    skill: str
    classification: str = Field(description="demonstrated | transferable | needs_improvement | missing_qualification")
    evidence: str
    recommendation: str


class GapAnalysis(BaseModel):
    gaps: list[GapItem]


class TailoredRole(BaseModel):
    employment_index: int
    bullets: list[str] = Field(description="Rewordings of the given bullets only; no new facts or numbers")


class TailoredResume(BaseModel):
    summary: str
    core_skills: list[str]
    roles: list[TailoredRole]


class CoverLetterOut(BaseModel):
    paragraphs: list[str]


class ScreeningQuestion(BaseModel):
    question: str
    answer: str | None = Field(description="Only if the verified profile answers it; otherwise null")
    evidence: str | None
    is_declaration: bool


class ScreeningOut(BaseModel):
    questions: list[ScreeningQuestion]


class EmailClassification(BaseModel):
    category: str = Field(description="confirmation | recruiter | interview | rejection | offer | other")
    company: str | None
    job_title: str | None
    interview_datetime_iso: str | None
    interview_mode: str | None
    summary: str
    suggested_reply: str | None


class STARExample(BaseModel):
    question: str
    situation: str
    task: str
    action: str
    result: str
    source: str = Field(description="Which verified profile item this is based on")


class InterviewPrepOut(BaseModel):
    likely_questions: list[str]
    star_examples: list[STARExample]
    scenarios: list[str]
    questions_to_ask: list[str]
    salary_talking_points: list[str]
    company_notes: list[str]


class WordingSuggestion(BaseModel):
    term: str
    recommended_text: str
    existing_text: str | None


class WordingOut(BaseModel):
    suggestions: list[WordingSuggestion]


class LinkedInRec(BaseModel):
    area: str
    current: str | None
    suggestion: str
    reason: str
    priority: str


class LinkedInReview(BaseModel):
    completeness_score: int
    recommended_headline: str
    recommended_about: str
    missing_keywords: list[str]
    recommendations: list[LinkedInRec]
