"""Resume file validation and text extraction (PDF, DOCX, TXT)."""

import io
import re
import zipfile

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED = {".pdf": "application/pdf",
           ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
           ".txt": "text/plain", ".md": "text/plain"}
# Active content we refuse in uploaded resumes (a lightweight malware screen; run ClamAV in front for more).
_PDF_ACTIVE = [b"/JavaScript", b"/JS ", b"/Launch", b"/EmbeddedFile", b"/OpenAction /JavaScript", b"/RichMedia"]


class UploadRejected(ValueError):
    pass


def validate_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Returns (extension, mime). Raises UploadRejected with a user-facing reason."""
    name = (filename or "").lower().strip()
    ext = next((e for e in ALLOWED if name.endswith(e)), None)
    if ext is None:
        raise UploadRejected("Upload a PDF, DOCX or TXT file")
    if not data:
        raise UploadRejected("The file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadRejected("File too large (max 5 MB)")
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise UploadRejected("This is not a valid PDF file")
        if any(tok in data for tok in _PDF_ACTIVE):
            raise UploadRejected("The PDF contains active content (scripts or embedded files) and was rejected")
    elif ext == ".docx":
        if not data.startswith(b"PK"):
            raise UploadRejected("This is not a valid DOCX file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if "word/document.xml" not in names:
                    raise UploadRejected("This is not a valid DOCX file")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise UploadRejected("The document contains macros and was rejected")
                if sum(i.file_size for i in z.infolist()) > 50 * 1024 * 1024:
                    raise UploadRejected("The document expands to an unsafe size")
        except zipfile.BadZipFile as e:
            raise UploadRejected("This is not a valid DOCX file") from e
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as e:
            raise UploadRejected("Text files must be UTF-8") from e
    return ext, ALLOWED[ext]


def extract_text(ext: str, data: bytes) -> str:
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages[:15])
    elif ext == ".docx":
        import docx

        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        text = "\n".join(parts)
    else:
        text = data.decode("utf-8")
    return clean_text(text)


def clean_text(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()[:40000]
