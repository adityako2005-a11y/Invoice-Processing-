"""Keeps a copy of each processed PDF and draws its pages, so a reviewer can see the original.

Copies go in the documents folder, or in the database when that is PostgreSQL.

Display only: decisions never depend on these copies.
"""

import hashlib
import io
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import pypdfium2 as pdfium
import streamlit as st

from apkit import storage
from apkit.database import delete_file, get_file, is_postgres, list_files, put_file
from apkit.policy import MAX_FILE_BYTES

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
FOLDER = ROOT / "documents"

_LOCK = threading.Lock()  # pdfium is not thread-safe, and each browser session runs in its own thread


def save(content: bytes) -> str:
    """Returns the fingerprint that `find` takes. A file over the size limit is not kept."""
    file_hash = hashlib.sha256(content).hexdigest()
    if len(content) > MAX_FILE_BYTES:
        return file_hash
    if is_postgres(storage.DEFAULT_DB):
        put_file(storage.DEFAULT_DB, "pdf", file_hash, content, datetime.now(timezone.utc).isoformat())
    else:
        FOLDER.mkdir(exist_ok=True)
        (FOLDER / f"{file_hash}.pdf").write_bytes(content)
    return file_hash


def find(file_hash: str) -> bytes | None:
    """The PDF for a run: the kept copy, or a sample file with the same contents."""
    if is_postgres(storage.DEFAULT_DB):
        if content := get_file(storage.DEFAULT_DB, "pdf", file_hash):
            return content
    elif (kept := FOLDER / f"{file_hash}.pdf").exists():
        return kept.read_bytes()
    return next((content for path in SAMPLES.glob("*.pdf")
                 if hashlib.sha256(content := path.read_bytes()).hexdigest() == file_hash), None)


def clear(keep: set[str] = frozenset()) -> None:
    if is_postgres(storage.DEFAULT_DB):
        for name in set(list_files(storage.DEFAULT_DB, "pdf")) - set(keep):
            delete_file(storage.DEFAULT_DB, "pdf", name)
        return
    for path in FOLDER.glob("*.pdf"):
        if path.stem not in keep:
            path.unlink(missing_ok=True)


@st.cache_data(max_entries=50, show_spinner=False)
def page_count(content: bytes) -> int:
    """0 if the file cannot be opened. Processing the file reports the reason."""
    if len(content) > MAX_FILE_BYTES:
        return 0
    try:
        with _LOCK:
            document = pdfium.PdfDocument(content)
            try:
                return len(document)
            finally:
                document.close()
    except Exception:  # damaged and locked files raise different errors
        return 0


@st.cache_data(max_entries=60, show_spinner=False)
def page_image(content: bytes, index: int, pixels: int) -> bytes | None:
    """PNG of one page, with its longer side `pixels` long whatever the page size."""
    try:
        with _LOCK:
            document = pdfium.PdfDocument(content)
            try:
                page = document[index]
                image = page.render(scale=pixels / max(page.get_size())).to_pil()
            finally:
                document.close()
    except Exception:
        return None
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@st.cache_data(max_entries=50, show_spinner=False)
def has_text(content: bytes) -> bool:
    """False for a scan, which is only a picture."""
    try:
        with _LOCK:
            document = pdfium.PdfDocument(content)
            try:
                return any(page.get_textpage().count_chars() for page in document)
            finally:
                document.close()
    except Exception:
        return False


def _whole(text: str) -> re.Pattern:
    """The text on its own, so 80 is not found inside 1,800 or 80.50."""
    return re.compile(r"(?<![A-Za-z0-9])(?<!\d[.,])" + r"\s+".join(map(re.escape, text.split())) + r"(?![A-Za-z0-9])(?![.,]\d)", re.I)


def _boxes(page, start: int, text: str) -> list[tuple[float, float, float, float]]:
    """Left, bottom, right and top of a piece of text, one box for each printed line it runs over."""
    found, at = [], start
    for piece in re.split(r"(\r?\n)", text):
        if piece.strip():
            chars = [page.get_charbox(at + i, loose=True) for i, c in enumerate(piece) if not c.isspace()]
            found.append((min(c[0] for c in chars), min(c[1] for c in chars), max(c[2] for c in chars), max(c[3] for c in chars)))
        at += len(piece)
    return found


@st.cache_data(max_entries=50, show_spinner=False)
def locate(content: bytes, targets: tuple) -> list[tuple[int, int, float, float, float, float]]:
    """Where each target is printed: its index, the page, then left, top, width and height as shares of the page.

    One that cannot be found is left out.
    """
    spots, near = [], 40  # points below its item within which a value still belongs to that line
    try:
        with _LOCK:
            document = pdfium.PdfDocument(content)
            try:
                sheets = [(number, page.get_mediabox(), text := page.get_textpage(), text.get_text_range())
                          for number, page in enumerate(document) if not page.get_rotation()]
                for index, target in enumerate(targets):
                    places = []
                    for number, edges, text, words in sheets:

                        def find(texts):
                            for wanted in texts:
                                if hits := [_boxes(text, m.start(), m[0]) for m in _whole(wanted).finditer(words)]:
                                    return hits
                            return []

                        hits = find(target.texts)
                        if target.row and target.texts != target.row:
                            anchors = [a[0] for a in find(target.row)]
                            reach = [(gap, h[0][0], h) for h in hits for a in anchors if -4 <= (gap := round(a[1] - h[0][1])) <= near]
                            hits = [min(reach)[2]] if reach else []
                        places += [(number, h, edges) for h in hits]
                    if not places:
                        continue
                    number, found, (left, bottom, right, top) = places[-1 if target.last else 0]
                    wide, high, pad = right - left, top - bottom, 2
                    spots += [(index, number, (x0 - left - pad) / wide, (top - y1 - pad / 2) / high, (x1 - x0 + 2 * pad) / wide, (y1 - y0 + pad) / high)
                              for x0, y0, x1, y1 in found]
            finally:
                document.close()
    except Exception:  # marks are a convenience; the page is still shown without them
        return []
    kept = {}
    for spot in spots:  # two checks can point at one value: the failure wins over the warning
        place = spot[1:]
        if place not in kept or targets[kept[place][0]].status == "warning":
            kept[place] = spot
    return list(kept.values())
