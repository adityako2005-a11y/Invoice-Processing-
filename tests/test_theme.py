"""The colour palettes."""

import re

import pytest
from streamlit import config

from apkit import storage
from interface import charts, shell, theme
from test_stage_3 import ROOT
from test_stage_4 import app, go, html, process  # noqa: F401


@pytest.fixture(autouse=True)
def as_it_was(monkeypatch):
    before = {f"theme.{k}": config.get_option(f"theme.{k}") for k in theme.OPTIONS}
    monkeypatch.setattr(theme, "_now", theme.PASTEL)
    yield
    for key, value in before.items():
        config.set_option(key, value)


def test_the_palette_is_switched_in_settings_and_back(app):  # noqa: F811
    go(app, shell.SETTINGS)
    choice = app.radio(key="colours")
    assert choice.value == theme.PASTEL
    choice.set_value(theme.SOLID).run()
    assert not app.exception and app.radio(key="colours").value == theme.SOLID == theme.chosen(storage.DEFAULT_DB)
    assert config.get_option("theme.primaryColor") == "#1F4373" and config.get_option("theme.sidebar.backgroundColor") == "#172A45"
    process(app, "01_clean_laptops.pdf")
    go(app, shell.DASHBOARD)
    drawn = charts.pie({"Cancelled": 1}, 200).to_dict()["encoding"]["color"]["scale"]["range"]
    assert "#A83532" in drawn and "#EBA3A5" not in drawn
    go(app, shell.SETTINGS)
    app.radio(key="colours").set_value(theme.PASTEL).run()
    assert not app.exception and config.get_option("theme.primaryColor") == "#0B5D52" and theme.colour("bad") == "#EBA3A5"


def test_dark_mode_reaches_widgets_charts_and_pages(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    go(app, shell.SETTINGS)
    app.radio(key="colours").set_value(theme.DARK).run()
    assert not app.exception and config.get_option("theme.base") == "dark" and config.get_option("theme.backgroundColor") == "#182025"
    assert "color-scheme: dark" in html(app) and theme.colour("surface") == "#182025"
    for page in (shell.DASHBOARD, shell.QUEUE, shell.INVOICES, shell.ORDERS, shell.PROCESS):
        go(app, page)
    go(app, shell.SETTINGS)
    app.radio(key="colours").set_value(theme.SOLID).run()  # straight across, without going through Pastel
    assert config.get_option("theme.base") == "light" and config.get_option("theme.backgroundColor") == "#FFFFFF"
    assert "color-scheme: dark" not in html(app)


def test_all_palettes_have_the_same_names_and_match_the_charts():
    """A colour missing from one would be drawn as nothing."""
    tokens = {name: dict(re.findall(r"--([a-z-]+): (#[0-9A-F]{6})", (ROOT / file).read_text(encoding="utf-8").split("}")[0]))
              for name, file in ((theme.PASTEL, "style.css"), *theme.FILES.items())}
    assert set(tokens[theme.PASTEL]) == set(tokens[theme.SOLID]) == set(tokens[theme.DARK])
    for name, colours in theme._CHARTS.items():
        assert colours == {k: tokens[name][k] for k in colours}
