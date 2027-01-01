"""The colour palettes. The choice is kept with the other settings, so it is the same for everyone using the app."""

import tomllib
from pathlib import Path

import streamlit as st
from streamlit import config

from apkit import settings

ROOT = Path(__file__).parent.parent
PASTEL, SOLID, DARK = "Pastel", "Solid", "Dark"
FILES = {SOLID: "solid.css", DARK: "dark.css"}  # read after style.css, which is Pastel
# What charts draw with. The style sheets hold the same values under the same names
_CHARTS = {
    PASTEL: {"good": "#8CCBAA", "warn": "#F2C873", "bad": "#EBA3A5", "busy": "#9CC0EA", "violet": "#B9A9E6", "quiet": "#C3CAD6",
             "surface": "#FFFFFF"},
    SOLID: {"good": "#3F9A72", "warn": "#D0902A", "bad": "#A83532", "busy": "#2F6DB5", "violet": "#6B5596", "quiet": "#9AA3B2",
            "surface": "#FFFFFF"},
    DARK: {"good": "#4FA97C", "warn": "#D9A441", "bad": "#D9696D", "busy": "#5E97D6", "violet": "#9381CF", "quiet": "#6B7885",
           "surface": "#182025"}}
# What differs from .streamlit/config.toml, for Streamlit's own widgets
_WIDGETS = {PASTEL: {}, SOLID: {
    "primaryColor": "#1F4373", "linkColor": "#1F4373", "textColor": "#131B2A", "borderColor": "#D8DDE5",
    "greenColor": "#3F9A72", "orangeColor": "#D0902A", "redColor": "#A83532", "blueColor": "#2F6DB5", "violetColor": "#6B5596",
    "greenBackgroundColor": "#D5EBE0", "greenTextColor": "#1F6B4A", "orangeBackgroundColor": "#F7E3BF", "orangeTextColor": "#7F5200",
    "redBackgroundColor": "#F4D3D1", "redTextColor": "#9A2C2A", "blueBackgroundColor": "#D3E2F4", "blueTextColor": "#1F4F87",
    "violetBackgroundColor": "#E0D9EE", "violetTextColor": "#4E3C75",
    "sidebar.backgroundColor": "#172A45", "sidebar.secondaryBackgroundColor": "#1F3553", "sidebar.textColor": "#FFFFFF",
    "sidebar.borderColor": "#172A45", "sidebar.orangeBackgroundColor": "#D0902A", "sidebar.orangeTextColor": "#131B2A"}, DARK: {
    "base": "dark", "primaryColor": "#5CC2AE", "linkColor": "#5CC2AE", "textColor": "#E8EDEF", "borderColor": "#2F3B42",
    "backgroundColor": "#182025", "secondaryBackgroundColor": "#212B31",
    "greenColor": "#4FA97C", "orangeColor": "#D9A441", "redColor": "#D9696D", "blueColor": "#5E97D6", "violetColor": "#9381CF",
    "yellowColor": "#D9C65A", "grayColor": "#8997A1",
    "greenBackgroundColor": "#1A3328", "greenTextColor": "#9ADDB9", "orangeBackgroundColor": "#3A2D14", "orangeTextColor": "#F2CD86",
    "redBackgroundColor": "#3B1D20", "redTextColor": "#F3A9AB", "blueBackgroundColor": "#1A2C41", "blueTextColor": "#A9CCF3",
    "violetBackgroundColor": "#2A2440", "violetTextColor": "#CBBFF2", "yellowBackgroundColor": "#3A3415", "yellowTextColor": "#EBDD92",
    "grayBackgroundColor": "#252F36", "grayTextColor": "#B4C0C8",
    "dataframeBorderColor": "#2F3B42", "dataframeHeaderBackgroundColor": "#212B31", "dataframeHeaderTextColor": "#A3B0B8",
    "sidebar.backgroundColor": "#141B1F", "sidebar.secondaryBackgroundColor": "#212B31", "sidebar.textColor": "#E8EDEF",
    "sidebar.borderColor": "#2F3B42", "sidebar.orangeBackgroundColor": "#3A2D14", "sidebar.orangeTextColor": "#F2CD86"}}
OPTIONS = sorted(set().union(*_WIDGETS.values()))
_now = PASTEL


def chosen(db) -> str:
    name = settings.read("colours", PASTEL, db)
    return name if name in _CHARTS else PASTEL


def choose(name: str, db) -> None:
    settings.write("colours", name, db)


def colour(name: str) -> str:
    return _CHARTS[_now][name]


def _widgets(name: str) -> dict[str, str]:
    file = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
    flat = {**file, **{f"sidebar.{k}": v for k, v in file["sidebar"].items()}}
    return {k: _WIDGETS[name].get(k, flat[k]) for k in OPTIONS}


def style() -> None:
    """The style sheet of the palette in use. Called first, so the passcode screen has it too."""
    if _now in FILES:
        st.html(ROOT / FILES[_now])


def apply(db) -> None:
    """Streamlit sends its theme when a run starts, so a change needs one more run to show."""
    global _now
    before, _now = _now, chosen(db)
    wanted = {f"theme.{k}": v for k, v in _widgets(_now).items()}
    if before != _now or any(config.get_option(k) != v for k, v in wanted.items()):
        for k, v in wanted.items():
            config.set_option(k, v)
        st.rerun()
