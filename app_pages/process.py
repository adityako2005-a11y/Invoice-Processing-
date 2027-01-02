"""Invoice Intake: upload a PDF or let the mailbox bring them in, then see the decision."""

import time

import streamlit as st

from apkit.policy import MAX_PAGES
from interface import arrivals, components, data, insight, jobs, record, shell, viewer
from interface.text import plain


BACK = "Back to emails and upload"


def bring_into_view(key: str, block: str) -> None:
    """Scrolls to a container once, so progress and results are not missed below the fold. `key` is never user input."""
    st.html(f"<script>document.querySelector('.st-key-{key}')?.scrollIntoView("
            f"{{behavior: 'smooth', block: '{block}'}})</script>", unsafe_allow_javascript=True)


def start_again() -> None:
    """Puts the page back as it was before the upload. A new key is the only way to empty an uploader."""
    for key in ("result", "split_runs", "split_choice"):
        st.session_state.pop(key, None)
    st.session_state["uploads"] = st.session_state.get("uploads", 0) + 1


if st.session_state.get("show_activity"):
    action = shell.header("Work", "Invoice Intake", "Every email received, and what became of each attachment.", trail="Email activity")
    action.button("Back to Invoice Intake", icon=":material/arrow_back:", key="activity_back",
                  on_click=st.session_state.pop, args=("show_activity", None))
    arrivals.live(arrivals.activity)
    arrivals.peek()
    st.stop()

def pick_invoice(result: dict) -> dict:
    """For a file that held several invoices: a choice between them. Otherwise the result as it is."""
    split = st.session_state.get("split_runs") or []
    if result["run_id"] not in split:
        return result
    saved = {r["run_id"]: r for r in data.history() if r["run_id"] in split}
    st.info(f"This file held {len(split)} invoices. Each one was processed separately.", icon=":material/call_split:")
    chosen = st.segmented_control("Invoice", [i for i in split if i in saved], default=result["run_id"], key="split_choice", required=True,
                                  format_func=lambda i: f"{insight.field(saved[i], 'invoice_number') or f'Invoice {split.index(i) + 1}'}: {insight.LABELS[saved[i]['status']]}")
    return saved.get(chosen, result)


if not jobs.current() and (result := st.session_state.get("result")):
    top = st.container()  # filled once it is known which invoice of the file is shown
    result = pick_invoice(result)
    result = next((r for r in data.history() if r["run_id"] == result["run_id"]), result)  # the saved record, as on the other pages
    with top:
        action = record.header(result, "Work", "Invoice Intake")
        action.button(BACK, icon=":material/arrow_back:", key="back", on_click=start_again, type="primary")
    record.show(result, "latest", opens_on="fields")  # it was just read, so what was read comes first
    if st.session_state.pop("reveal", False):
        bring_into_view("page_header", "start")
    st.stop()

action = shell.header("Work", "Invoice Intake", "Upload a PDF, or let your mailbox bring them in. Both go through the same checks.")
busy = jobs.current() is not None
# Fills a laptop screen without scrolling, and leaves room for the progress steps while one is running.
height = f"clamp(270px, calc(100vh - {390 if busy else 230}px), 430px)"
if not busy:  # nothing comes below the preview yet, so it takes the whole screen
    height = "max(270px, calc(100vh - 290px))"
uploader = f"upload_{st.session_state.get('uploads', 0)}"
chosen = bool(st.session_state.get(uploader))
if chosen and not busy:  # the way back to the page as it was
    action.button(BACK, icon=":material/arrow_back:", key="back", on_click=start_again, type="primary")
else:
    action.html(shell.service_pills())
# The mailbox (or the preview) on the left, the upload card on the right. Once a file is chosen, the preview is the main thing.
right, left = st.columns([2, 1] if chosen else 2, gap="small")
# Both cards stretch, so the shorter upload card leaves no blank area under itself.
with left, st.container(key="intake", border=True, height="stretch", gap="xsmall"):
    st.html(components.panel_head("Upload a PDF", f"Up to {MAX_PAGES} pages"))
    upload = st.file_uploader("Upload a PDF invoice", type=["pdf"], disabled=busy, key=uploader, label_visibility="collapsed")
    content = upload.getvalue() if upload else None
    if st.button("Analysing" if busy else "Analyse Invoice", type="primary", disabled=busy or not content,
                 icon="spinner" if busy else ":material/document_scanner:", width="stretch", key="analyse"):
        jobs.start(upload.name, content)
        st.rerun()
# The preview takes the place of the mailbox once a file is chosen, so there is one thing to look at.
with right, st.container(key="preview", border=True, height="stretch", gap="xsmall"):
    if content:
        viewer.viewer(upload.name, content, "intake", height)
    elif busy:  # the reader left the page and came back
        st.html(components.panel_head("Document preview"))
        st.html(components.blank_document("Analysis in progress", "The result will appear below."))
    else:
        arrivals.live(arrivals.mailbox)

if message := st.session_state.get("job_error"):
    st.error(plain(message), icon=":material/error:")

if job := jobs.current():
    with st.container(key="progress", gap="xsmall"):
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            st.markdown(f"### Analysing {plain(job['name'])}", width="content")
            clock = st.empty()
        progress, shown = st.empty(), (None, None)
    bring_into_view("progress", "nearest")
    while not job["future"].done():
        now = (job["stage"], int(time.monotonic() - job["started"]))
        if now[0] != shown[0]:
            progress.html(components.live_tracker(now[0]))
        if now[1] != shown[1]:
            clock.caption(f"{now[1]} s elapsed. You can use other pages while this runs.", width="content")
        shown = now
        time.sleep(0.2)
    st.session_state["reveal"] = True
    st.rerun()
else:
    arrivals.live(arrivals.arrivals)
