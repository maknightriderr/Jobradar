"""Resume Intelligence: evidence thresholds, no fabrication, master changes only with explicit approval."""

from sqlalchemy import select

from app.models import Resume, ResumeRecommendation, ResumeVersion
from app.resume_intelligence import engine
from app.services.profile import master_resume
from tests.conftest import scored_job


def _market(db, owner, profile, n, extra_text, start=0):
    for i in range(n):
        scored_job(db, profile, owner, score=85, url=f"https://m.example/jobs/{start + i}", company=f"Co{start + i}",
                   description="Customer Project Manager for telecom delivery. " + extra_text)


def test_one_unusual_vacancy_does_not_drive_a_recommendation(db, owner, profile):
    _market(db, owner, profile, 1, "Must know PRINCE2 and SAP Basis.")
    _market(db, owner, profile, 9, "Stakeholder management and governance.", start=1)
    engine.generate(db, owner)
    db.commit()
    recs = db.scalars(select(ResumeRecommendation)).all()
    assert not any("prince2" in (r.market_requirement or "").lower() for r in recs)
    assert not any("sap" in (r.market_requirement or "").lower() for r in recs)


def test_term_without_evidence_asks_user_instead_of_inventing(db, owner, profile):
    _market(db, owner, profile, 6, "PRINCE2 practitioner required. Stakeholder management.")
    engine.generate(db, owner)
    db.commit()
    rec = db.scalar(select(ResumeRecommendation).where(ResumeRecommendation.market_requirement.ilike("%prince2%")))
    assert rec is not None
    assert rec.status == "needs_user_input" and rec.recommended_text is None
    assert rec.question_for_user


def test_master_changes_only_on_approval_and_original_is_kept(db, owner, profile):
    _market(db, owner, profile, 6, "Governance and risk management. Telecom delivery.")
    _, before = master_resume(db, owner.id)
    engine.generate(db, owner)
    db.commit()
    recs = db.scalars(select(ResumeRecommendation).where(ResumeRecommendation.status == "pending")).all()
    assert recs, "expected at least one evidence-backed recommendation"
    _, still = master_resume(db, owner.id)
    assert still.id == before.id  # generating recommendations changes nothing
    rec = recs[0]
    v = engine.decide(db, rec, owner, "approve")
    db.commit()
    _, after = master_resume(db, owner.id)
    assert after.id == v.id and after.version_no == before.version_no + 1
    assert after.parent_version_id == before.id
    orig = db.scalar(select(Resume).where(Resume.kind == "original_master"))
    assert db.get(ResumeVersion, orig.current_version_id).content_text == before.content_text  # upload untouched
    assert db.get(ResumeVersion, before.id).content_text == before.content_text  # old version intact


def test_rejected_recommendation_is_not_suggested_again(db, owner, profile):
    _market(db, owner, profile, 6, "Governance and risk management. Telecom delivery.")
    engine.generate(db, owner)
    db.commit()
    for r in db.scalars(select(ResumeRecommendation)).all():
        engine.decide(db, r, owner, "reject")
    db.commit()
    n_before = len(db.scalars(select(ResumeRecommendation)).all())
    engine.generate(db, owner)
    db.commit()
    assert len(db.scalars(select(ResumeRecommendation)).all()) == n_before


def test_viewer_cannot_decide(db, owner, viewer, profile):
    import pytest

    _market(db, owner, profile, 6, "Governance and risk management.")
    engine.generate(db, owner)
    db.commit()
    rec = db.scalars(select(ResumeRecommendation)).first()
    with pytest.raises(engine.RecommendationError):
        engine.decide(db, rec, viewer, "approve")


def test_ats_analysis_reports_structure():
    from tests.conftest import RESUME

    a = engine.ats_analysis(RESUME)
    assert a["bullets"] >= 5
    assert "quantified_bullets" in a
