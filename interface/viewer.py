"""PDF preview with page, zoom and full-screen controls, and marks on the values that need attention."""

import base64
import hashlib
from html import escape

import streamlit as st

from . import documents
from .components import empty_state
from .marks import Target

ZOOM = (50, 75, 100, 125, 150, 200, 300)  # percent of the panel width
WHOLE = 0  # the zoom level that fits the whole page in the panel
TALL = "clamp(460px, calc(100vh - 235px), 1100px)"
FULL = "calc(100vh - 270px)"


@st.fragment
def viewer(name: str, content: bytes, place: str, height: str = TALL, marks: tuple[Target, ...] = (), numbers: dict | None = None,
           fields: tuple[tuple[int, Target], ...] = (), actions: bool = False) -> None:
    """`height` is a CSS length. A fragment, so turning a page or zooming redraws only the preview.

    `fields` are values to outline although nothing is wrong with them, each with the number that names it.
    """
    _workspace(name, content, place, height, marks, numbers or {}, fields, actions=actions)


@st.dialog("Invoice document", width="large")
def _full_screen(name: str, content: bytes, place: str, marks: tuple[Target, ...], numbers: dict,
                 fields: tuple[tuple[int, Target], ...]) -> None:
    with st.container(key=f"fullscreen_{place}", gap="xsmall"):
        _workspace(name, content, f"{place}_full", FULL, marks, numbers, fields, full=True)


def open_document(name: str, content: bytes) -> None:
    """The PDF on its own, in a pop-up."""
    _full_screen(name, content, "peek", (), {}, ())


def _set(key: str, value) -> None:
    st.session_state[key] = value


def _workspace(name: str, content: bytes, place: str, height: str, marks: tuple[Target, ...], numbers: dict,
               fields: tuple[tuple[int, Target], ...] = (), full: bool = False, actions: bool = False) -> None:
    pages = documents.page_count(content)
    key = f"{place}_{hashlib.sha256(content).hexdigest()[:10]}"
    size = f"{pages} page{'' if pages == 1 else 's'}" if pages else f"{len(content) / 1024:,.0f} KB"
    title = f'<div class="docname"><b title="{escape(name)}">{escape(name)}</b><small>{size}</small></div>'
    if not pages:
        st.html(title)
        st.html(f'<div class="canvas" style="height:{height}">' + empty_state(
            "scan", "No preview for this file", "It may be damaged or password protected. Analysing it will say why.") + "</div>")
        return

    if actions:  # download and full screen sit beside the file name
        with st.container(key=f"dochead_{key}", horizontal=True, vertical_alignment="center", gap="xsmall"):
            st.html(title)
            st.download_button("Download", content, name, "application/pdf", key=f"get_{key}", icon=":material/download:",
                               on_click="ignore")
            if st.button("Full screen", key=f"full_{key}", icon=":material/fullscreen:"):
                _full_screen(name, content, place, marks, numbers, fields)
    else:
        st.html(title)
    page = min(st.session_state.get(f"page_{key}", 1), pages)
    level = st.session_state.get(f"zoom_{key}", 100)
    spots = documents.locate(content, marks) if marks else []
    read = documents.locate(content, tuple(t for _, t in fields)) if fields else []
    shown = True
    with st.container(key=f"tools_{key}", horizontal=True, vertical_alignment="center", gap="xsmall"):
        if pages > 1:
            st.button("Previous page", key=f"back_{key}", icon=":material/chevron_left:", size="small", disabled=page == 1,
                      on_click=_set, args=(f"page_{key}", page - 1))
            st.html(f'<span class="reading">{page} / {pages}</span>', width="content")
            st.button("Next page", key=f"next_{key}", icon=":material/chevron_right:", size="small", disabled=page == pages,
                      on_click=_set, args=(f"page_{key}", page + 1))
        smaller, larger = [z for z in ZOOM if z < (level or 75)], [z for z in ZOOM if z > (level or 75)]
        st.button("Zoom out", key=f"out_{key}", icon=":material/zoom_out:", size="small", disabled=not smaller,
                  on_click=_set, args=(f"zoom_{key}", smaller[-1] if smaller else level))
        st.html(f'<span class="reading">{f"{level}%" if level else "Page"}</span>', width="content")
        st.button("Zoom in", key=f"in_{key}", icon=":material/zoom_in:", size="small", disabled=not larger,
                  on_click=_set, args=(f"zoom_{key}", larger[0] if larger else level))
        st.button("Fit width" if level == WHOLE else "Fit page", key=f"fit_{key}", size="small",
                  icon=":material/fit_width:" if level == WHOLE else ":material/fit_page:",
                  on_click=_set, args=(f"zoom_{key}", 100 if level == WHOLE else WHOLE))
        if not full and not actions and st.button("Full screen", key=f"full_{key}", icon=":material/fullscreen:", size="small"):
            _full_screen(name, content, place, marks, numbers, fields)
        if spots or read:
            shown = st.toggle("Highlights", True, key=f"marks_{key}")

    image = documents.page_image(content, page - 1, 1100 * max(level, 100) // 100 * (2 if full and level <= 150 else 1))
    if not image:
        return
    boxes = _boxes(marks, spots, fields, read, page - 1) + _pins(marks, spots, numbers, page - 1) if shown else ""
    fit = "height:100%" if level == WHOLE else f"width:{level}%"
    source = base64.b64encode(image).decode("ascii")
    st.html(f'<div class="canvas" style="height:{height}" tabindex="0" role="region" aria-label="Invoice preview" data-page="{page}">'
            f'<div class="sheet{" whole" if level == WHOLE else ""}" style="{fit}"><img alt="Page {page} of {escape(name)}" '
            f'src="data:image/png;base64,{source}">{boxes}</div></div>')
    if full and numbers and shown:  # elsewhere the findings carry the numbers
        st.html(_key(marks, spots, numbers, pages))
    elif marks and not fields and not documents.has_text(content):  # beside the fields, their own note says so
        st.caption("This is a scanned image, so the values to check cannot be marked on it.")


def _boxes(marks: tuple[Target, ...], spots: list, fields: tuple, read: list, page: int) -> str:
    """One box for each printed value. A value that is both read and wrong gets a single box, in the colour of the problem."""
    html, wrong = "", {spot[1:]: marks[spot[0]] for spot in spots}

    def box(place: tuple, status: str, title: str, field: str = "") -> str:
        _, x, y, w, h = place
        return (f'<span class="spot {status}"{field} style="left:{x:.3%};top:{y:.3%};width:{w:.3%};height:{h:.3%}" title="{escape(title)}"></span>')

    for i, *place in read:
        place, (field, target) = tuple(place), fields[i]
        mark = wrong.pop(place, None)
        if place[0] == page:
            title = f"{mark.label}: {mark.reason}" if mark else ", ".join(t for t in (target.label, target.reason) if t)
            html += box(place, mark.status if mark else "read", title, f' data-f="{field}"')
    return html + "".join(box(place, m.status, f"{m.label}: {m.reason}") for place, m in wrong.items() if place[0] == page)


def _pins(marks: tuple[Target, ...], spots: list, numbers: dict, page: int) -> str:
    """The numbers sit in the page margin, level with their marks, so they never cover a printed figure."""
    pins, placed = "", []
    for i, on, x, y, w, h in spots:
        middle, n = y + h / 2, numbers.get((marks[i].label, marks[i].item))
        if on != page or n is None or any(n == other and abs(middle - at) < 0.012 for at, other in placed):
            continue
        beside = sum(abs(middle - at) < 0.012 for at, _ in placed)
        placed.append((middle, n))
        pins += f'<b class="pin {marks[i].status}" style="top:{middle:.3%};right:{3 + 17 * beside}px" aria-hidden="true">{n}</b>'
    return pins


def _key(marks: tuple[Target, ...], spots: list, numbers: dict, pages: int) -> str:
    """What each number on the page stands for."""
    entries = ""
    for n in sorted(set(numbers.values())):
        same = [(marks[i], on) for i, on, *_ in spots if numbers.get((marks[i].label, marks[i].item)) == n]
        if not same:
            continue
        status = "failed" if any(m.status == "failed" for m, _ in same) else "warning"
        on = f", page {', '.join(map(str, sorted({on + 1 for _, on in same})))}" if pages > 1 else ""
        labels = ", ".join(dict.fromkeys(m.label for m, _ in same))
        why = ", ".join(dict.fromkeys(m.reason for m, _ in same if m.reason != m.label))
        entries += f'<li class="{status}"><b>{n}</b><span>{escape(labels)}<small>{escape(why)}{on}</small></span></li>'
    return f'<ul class="spotkey" aria-label="Highlighted values">{entries}</ul>'


def missing(height: str = TALL) -> None:
    st.html(f'<div class="canvas" style="height:{height}">' + empty_state(
        "scan", "The original PDF was not kept", "It was processed before the app began keeping copies.") + "</div>")
