"""Render resumes and cover letters to ATS-friendly DOCX and PDF (single column, standard headings)."""

import io

HEADINGS = {"PROFESSIONAL SUMMARY", "CORE COMPETENCIES", "PROFESSIONAL EXPERIENCE", "CERTIFICATIONS", "EDUCATION",
            "EXPERIENCE", "SKILLS", "SUMMARY"}


def to_docx(text: str, title: str | None = None) -> bytes:
    import docx
    from docx.shared import Pt

    d = docx.Document()
    style = d.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    lines = text.splitlines()
    for i, line in enumerate(lines):
        s = line.rstrip()
        if not s:
            continue
        if i == 0 and title is None:
            d.add_heading(s, level=0)
        elif s.strip().upper() in HEADINGS:
            d.add_heading(s.strip().title(), level=1)
        elif s.lstrip().startswith(("•", "- ", "* ")):
            d.add_paragraph(s.lstrip("•-* ").strip(), style="List Bullet")
        else:
            d.add_paragraph(s)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def to_pdf(text: str) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm,
                            bottomMargin=15 * mm)
    flow, bullets = [], []

    def flush():
        if bullets:
            flow.append(ListFlowable([ListItem(Paragraph(escape(b), styles["BodyText"])) for b in bullets],
                                     bulletType="bullet", leftIndent=10))
            bullets.clear()

    for i, line in enumerate(text.splitlines()):
        s = line.rstrip()
        if not s:
            flush()
            flow.append(Spacer(1, 4))
            continue
        if s.lstrip().startswith(("•", "- ", "* ")):
            bullets.append(s.lstrip("•-* ").strip())
            continue
        flush()
        if i == 0:
            flow.append(Paragraph(escape(s), styles["Title"]))
        elif s.strip().upper() in HEADINGS:
            flow.append(Paragraph(escape(s.strip().title()), styles["Heading2"]))
        else:
            flow.append(Paragraph(escape(s), styles["BodyText"]))
    flush()
    doc.build(flow)
    return buf.getvalue()
