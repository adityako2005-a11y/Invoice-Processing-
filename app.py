"""Entry point: settings, passcode, navigation. The pages are in app_pages/ and their parts in interface/."""

import os
from pathlib import Path

import streamlit as st

SIDEBAR_WIDTH = 256
st.set_page_config(page_title="Invoice Intelligence", page_icon=":material/receipt_long:", layout="wide",
                   initial_sidebar_state=SIDEBAR_WIDTH)
st.html(Path(__file__).parent / "style.css")
loading = st.empty()  # covers the page until the first one is ready
STEPS = ("Starting up", "Connecting to the database", "Loading your invoices", "Opening the page")


def step(number: int) -> None:
    """Says on the loading screen what is being waited for. The bar fills by step, as the time each takes is not known."""
    if st.session_state.get("opened"):
        return
    before = st.session_state.get("step", 0)
    st.session_state["step"] = number = max(number, before)  # a rerun while opening does not go back
    start, end = (f"{100 * n // (len(STEPS) + 1)}%" for n in (min(before, number - 1), number))
    loading.html('<div class="opening" role="status"><div><span class="logo"><span class="ico brandmark" aria-hidden="true"></span></span>'
                 f'<strong>Invoice Processing System</strong><span>{STEPS[number - 1]}</span>'
                 f'<span class="bar"><i style="--from: {start}; width: {end}"></i></span></div></div>')


step(1)
# Below the loading screen, because the first import after a restart is slow on a small server
from apkit import database, storage  # noqa: E402
from interface import data, jobs, shell, theme, watcher  # noqa: E402

theme.style()


def secret(name: str) -> str | None:
    try:
        if name in st.secrets:
            return st.secrets[name]
    except FileNotFoundError:
        pass
    return os.environ.get(name)


if passcode := secret("APP_PASSCODE"):
    loading.empty()
shell.passcode_gate(passcode)
if key := secret("ANTHROPIC_API_KEY"):
    os.environ["ANTHROPIC_API_KEY"] = key


@st.cache_resource(show_spinner="Connecting to the database")
def connected(db) -> bool:
    """Tried once for each address. A failure is not remembered, so reloading the page tries again."""
    with database.connect(db):
        return True


def no_database(error: Exception) -> None:
    """The details can name the server, so they are not shown."""
    print(f"Database problem: {type(error).__name__}")
    loading.empty()
    st.error("The database cannot be reached. Check DATABASE_URL in the app's secrets, and that the database is running.")
    st.stop()


step(2)
try:
    storage.use(secret("DATABASE_URL"))
    connected(storage.DEFAULT_DB)
    theme.apply(storage.DEFAULT_DB)
except (ValueError, *database.Error) as error:
    no_database(error)
watcher.start(secret("MAIL_ADDRESS"), secret("MAIL_APP_PASSWORD"), secret("MAIL_SERVER"))

sections = shell.pages()
page = st.navigation(sections, position="hidden")
jobs.collect()
data.start()  # after a finished analysis is collected, so its result is in the history
try:
    step(3)
    shell.sidebar(sections, page)  # reads the history, which the page then shares
    shell.toast()
    if page.title != "Invoice Intake":
        st.session_state.pop("show_activity", None)  # coming back starts at the page itself
    step(4)
    page.run()
except (database.Unreachable, *database.Error) as error:  # it was there when the app started
    no_database(error)
finally:
    loading.empty()
    st.session_state["opened"] = True
