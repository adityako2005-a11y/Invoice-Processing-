"""Runs an analysis in the background, so clicking around the app cannot interrupt or repeat it."""

import time
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from apkit import pipeline, storage

from . import documents, insight

_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="invoice")


def current() -> dict | None:
    return st.session_state.get("job")


def start(name: str, content: bytes) -> None:
    if current():
        return
    job = {"name": name, "stage": "uploaded", "started": time.monotonic()}
    db = storage.DEFAULT_DB

    def work() -> dict:
        documents.save(content)
        return pipeline.process(name, content, db=db, on_stage=lambda stage: job.update(stage=stage),
                                keep=documents.save)

    job["future"] = _WORKERS.submit(work)
    st.session_state["job"] = job
    st.session_state.pop("result", None)
    st.session_state.pop("split_runs", None)
    st.session_state.pop("split_choice", None)
    st.session_state.pop("job_error", None)


def collect() -> None:
    """Pick up a finished analysis. Called at the top of every page."""
    job = current()
    if not job or not job["future"].done():
        return
    del st.session_state["job"]
    if error := job["future"].exception():
        st.session_state["job_error"] = f"{job['name']} was not processed: {error}"
        return
    result = job["future"].result()
    runs = result.pop("split_runs", None)
    st.session_state["result"] = result
    st.session_state["split_runs"] = runs
    notify(f"{job['name']}: {f'{len(runs)} invoices processed' if runs else insight.LABELS[result['status']]}")


def notify(message: str) -> None:
    """Show a toast on the next run, so it survives a rerun or a page change."""
    st.session_state["flash"] = message
