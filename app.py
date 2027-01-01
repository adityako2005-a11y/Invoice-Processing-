"""Entry point: settings, passcode, navigation. The pages are in app_pages/ and their parts in interface/."""

import os
from pathlib import Path

import streamlit as st

from apkit import database, storage
from interface import jobs, shell, theme, watcher

SIDEBAR_WIDTH = 256
st.set_page_config(page_title="AP Intelligence", page_icon=":material/receipt_long:", layout="wide",
                   initial_sidebar_state=SIDEBAR_WIDTH)
st.html(Path(__file__).parent / "style.css")
theme.style()


def secret(name: str) -> str | None:
    try:
        if name in st.secrets:
            return st.secrets[name]
    except FileNotFoundError:
        pass
    return os.environ.get(name)


shell.passcode_gate(secret("APP_PASSCODE"))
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
    st.error("The database cannot be reached. Check DATABASE_URL in the app's secrets, and that the database is running.")
    st.stop()


try:
    storage.use(secret("DATABASE_URL"))
    connected(storage.DEFAULT_DB)
except (ValueError, *database.Error) as error:
    no_database(error)
theme.apply(storage.DEFAULT_DB)
watcher.start(secret("MAIL_ADDRESS"), secret("MAIL_APP_PASSWORD"), secret("MAIL_SERVER"))

sections = shell.pages()
page = st.navigation(sections, position="hidden")
jobs.collect()
try:
    shell.sidebar(sections, page)
    shell.toast()
    if page.title != "Add Invoices":
        st.session_state.pop("show_activity", None)  # coming back starts at the page itself
    page.run()
except (database.Unreachable, *database.Error) as error:  # it was there when the app started
    no_database(error)
