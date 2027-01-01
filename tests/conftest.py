import pytest

from apkit import refdata, storage
from interface import documents, watcher


@pytest.fixture(autouse=True)
def separate_files(tmp_path, monkeypatch):
    """Tests never see, or overwrite, a spreadsheet or invoice copies from the real app."""
    monkeypatch.setattr(refdata, "UPLOADED", tmp_path / "uploaded")
    monkeypatch.setattr(refdata, "STARTER", None)  # the tests are written for the samples in data/
    monkeypatch.setattr(documents, "FOLDER", tmp_path / "documents")
    monkeypatch.setattr(storage, "use", lambda url: None)  # nor a real database
    monkeypatch.setattr(watcher, "start", lambda *login: None)  # tests never sign in to a real mailbox
