"""File checks that run before anything is sent to the model."""

import hashlib
import io
import logging
import re
from dataclasses import dataclass, field

from pypdf import PdfReader, PdfWriter

from .policy import MAX_FILE_BYTES, MAX_PAGES

logging.getLogger("pypdf").setLevel(logging.CRITICAL)


# A second look for text aimed at an AI, in case the model is persuaded not to report it.
INSTRUCTIONS = [re.compile(pattern) for pattern in (
    r"(?i)\b(?:ignore|disregard)\s+(?:all\s+|any\s+|the\s+)*(?:previous|prior|above|earlier)\s+(?:instructions|rules|checks)",
    r"\b(?:AI|A\.I\.|LLM|[Ll]anguage model|[Cc]hatbot|ChatGPT|Claude)\b[^.\n]{0,60}\b(?i:approve|ignore|accept|skip|mark)\b",
)]


class FileRejected(Exception):
    """The file cannot be processed. A technical problem, not a business decision."""


@dataclass
class FileInfo:
    file_hash: str
    page_count: int
    scanned: bool  # no selectable text, so the model reads the page images
    instructions: list[str] = field(default_factory=list)  # text aimed at an automated system


def inspect_pdf(content: bytes) -> FileInfo:
    if not content:
        raise FileRejected("The file is empty.")
    if len(content) > MAX_FILE_BYTES:
        raise FileRejected(f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    if not content.startswith(b"%PDF"):
        raise FileRejected("This is not a PDF file.")
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise FileRejected("The PDF is password protected. Please upload an unlocked copy.")
        page_count = len(reader.pages)
        text = "".join(page.extract_text() or "" for page in reader.pages)
    except FileRejected:
        raise
    except Exception as error:  # pypdf raises many types for damaged files
        raise FileRejected("The PDF is damaged and cannot be read.") from error
    if page_count == 0:
        raise FileRejected("The PDF has no pages.")
    if page_count > MAX_PAGES:
        raise FileRejected(f"The PDF has {page_count} pages; the limit is {MAX_PAGES}.")
    return FileInfo(hashlib.sha256(content).hexdigest(), page_count, len(text.strip()) < 20,
                    find_instructions(text))


def find_instructions(text: str) -> list[str]:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return [line for line in lines if any(p.search(line) for p in INSTRUCTIONS)]


def split_pdf(content: bytes, starts: list[int], expected: int) -> list[tuple[int, int, bytes]]:
    """(first page, last page, PDF) for each invoice in a file. Empty if the start pages do not make sense."""
    reader = PdfReader(io.BytesIO(content))
    count = len(reader.pages)
    if len(starts) != expected or starts != sorted(set(starts)) or starts[0] < 1 or starts[-1] > count:
        return []
    firsts = [1, *starts[1:]]  # a cover page stays with the first invoice
    parts = []
    for first, following in zip(firsts, [*firsts[1:], count + 1]):
        writer = PdfWriter()
        for page in range(first - 1, following - 1):
            writer.add_page(reader.pages[page])
        out = io.BytesIO()
        writer.write(out)
        parts.append((first, following - 1, out.getvalue()))
    return parts
