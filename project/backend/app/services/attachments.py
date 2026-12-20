"""Attachments of a session estimate: PDF and Word files turned into prompt text.

Path B (decision D1): the text is extracted here, with `pypdf` and `python-docx`, and
appended to the transcript. Any provider can read it, so it works with the fallback model.
The cost is that a scanned PDF or a diagram has no text layer and gives nothing: that is
reported as an unreadable file instead of sending the model an empty document.

The service knows nothing about HTTP. It raises `AttachmentError` subclasses that carry the
file name and a message, and the router maps each class to a status code (D8).
"""

import asyncio
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

from docx import Document
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.config import ServiceSettings

PDF_MAGIC = b"%PDF-"
# A .docx is a zip file
ZIP_MAGIC = b"PK\x03\x04"
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class AttachmentError(Exception):
    """Base of the errors a bad attachment can cause. Each one names the file."""

    def __init__(self, filename: str, message: str) -> None:
        super().__init__(f"{filename}: {message}")
        self.filename = filename
        self.message = message


class UnsupportedAttachmentType(AttachmentError):
    """Not a PDF or a .docx file (router: 415)."""


class AttachmentTooLarge(AttachmentError):
    """A size, file count or text limit was exceeded (router: 413)."""


class AttachmentUnreadable(AttachmentError):
    """Corrupt, encrypted or without text (router: 422)."""


@dataclass(frozen=True)
class Attachment:
    filename: str
    data: bytes


@dataclass(frozen=True)
class ExtractedAttachment:
    filename: str
    text: str


def safe_filename(filename: str | None) -> str:
    """The base name only, without control characters.

    The name goes into the separator line of the prompt, so a name with a line break could
    fake a new section of the prompt.
    """
    name = PurePath((filename or "").replace("\\", "/")).name
    name = _CONTROL_CHARS.sub("", name).strip()
    return name or "attachment"


def _kind(attachment: Attachment, name: str) -> str:
    # The extension and the first bytes must agree. The Content-Type header is set by the
    # client, so it is not trusted.
    lower = name.lower()
    if lower.endswith(".pdf") and attachment.data.startswith(PDF_MAGIC):
        return "pdf"
    if lower.endswith(".docx") and attachment.data.startswith(ZIP_MAGIC):
        return "docx"
    raise UnsupportedAttachmentType(
        name, "only PDF and Word (.docx) files are accepted"
    )


def _pdf_text(data: bytes, name: str) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise AttachmentUnreadable(name, "the PDF is password protected")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except AttachmentError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError, RecursionError) as exc:
        raise AttachmentUnreadable(
            name, "the PDF is corrupt or cannot be read"
        ) from exc


def _docx_text(data: bytes, name: str) -> str:
    try:
        document = Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise AttachmentUnreadable(
            name, "the Word file is corrupt or not a .docx"
        ) from exc
    lines = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(lines)


def extract_text(attachment: Attachment) -> ExtractedAttachment:
    """Extract the text of one file. Blocking: call it from a thread."""
    name = safe_filename(attachment.filename)
    kind = _kind(attachment, name)
    raw = (
        _pdf_text(attachment.data, name)
        if kind == "pdf"
        else _docx_text(attachment.data, name)
    )
    text = raw.strip()
    if not text:
        raise AttachmentUnreadable(
            name, "the file has no text (a scanned document or only images?)"
        )
    return ExtractedAttachment(filename=name, text=text)


def check_limits(attachments: list[Attachment], settings: ServiceSettings) -> None:
    """Count and size limits, checked before any parsing."""
    if len(attachments) > settings.ATTACHMENT_MAX_FILES:
        raise AttachmentTooLarge(
            "attachments", f"at most {settings.ATTACHMENT_MAX_FILES} files are accepted"
        )
    for attachment in attachments:
        if len(attachment.data) > settings.ATTACHMENT_MAX_FILE_BYTES:
            raise AttachmentTooLarge(
                safe_filename(attachment.filename),
                f"the file is larger than {settings.ATTACHMENT_MAX_FILE_BYTES} bytes",
            )
    if sum(len(a.data) for a in attachments) > settings.ATTACHMENT_MAX_TOTAL_BYTES:
        raise AttachmentTooLarge(
            "attachments",
            f"the files together are larger than {settings.ATTACHMENT_MAX_TOTAL_BYTES} bytes",
        )


def _extract_all(
    attachments: list[Attachment], settings: ServiceSettings
) -> list[ExtractedAttachment]:
    check_limits(attachments, settings)
    extracted = [extract_text(attachment) for attachment in attachments]
    if sum(len(item.text) for item in extracted) > settings.ATTACHMENT_MAX_TEXT_CHARS:
        raise AttachmentTooLarge(
            "attachments",
            f"the extracted text is longer than {settings.ATTACHMENT_MAX_TEXT_CHARS} characters",
        )
    return extracted


async def extract_attachments(
    attachments: list[Attachment], settings: ServiceSettings
) -> list[ExtractedAttachment]:
    """Check the limits and extract every file, in a thread so the event loop is free."""
    if not attachments:
        return []
    return await asyncio.to_thread(_extract_all, attachments, settings)


def append_to_transcript(transcript: str, extracted: list[ExtractedAttachment]) -> str:
    """The transcript followed by one `--- attachment: name ---` block per file. The
    transcript can be empty, when the turn is only files."""
    blocks = [f"--- attachment: {item.filename} ---\n{item.text}" for item in extracted]
    return "\n\n".join(part for part in [transcript.strip(), *blocks] if part)
