"""Dashboard charts."""

import altair as alt
import pandas as pd

from . import theme

# What each one is drawn in, by its name in the palette
COLOURS = {"Approved": "good", "Pending review": "warn", "Rejected": "bad", "Replaced": "violet", "Could not process": "quiet"}

ORDER_COLOURS = {"Open, not invoiced": "busy", "Open, partly invoiced": "warn", "Open, fully used": "good",
                 "Cancelled": "bad", "Closed": "violet", "On hold": "quiet"}


def _scale(colours: dict[str, str]):
    return alt.Scale(domain=list(colours), range=[theme.colour(c) for c in colours.values()])


def pie(counts: dict[str, int], height: int):
    total = sum(counts.values())
    frame = pd.DataFrame([{"Status": s, "Orders": n, "Share": n / total, "Order": i} for i, (s, n) in enumerate(counts.items())])
    return alt.Chart(frame).mark_arc(stroke=theme.colour("surface"), strokeWidth=2, outerRadius=height / 2 - 8).encode(
        theta=alt.Theta("Orders:Q", stack=True),
        color=alt.Color("Status:N", scale=_scale(ORDER_COLOURS), legend=None),
        order="Order:Q",
        tooltip=["Status:N", "Orders:Q", alt.Tooltip("Share:Q", format=".0%")],
    ).properties(height=height)


def trend(rows: list[dict], weekly: bool, height: int):
    frame = pd.DataFrame(rows)
    when = pd.to_datetime(frame["Period"])
    frame["Label"] = when.dt.strftime("%d %b" if (when.max() - when.min()).days < 300 else "%d %b %y")
    frame["Order"] = frame["Outcome"].map(list(COLOURS).index)
    few = frame["Period"].nunique() <= 14  # keeps a short period from drawing enormous bars
    width = {"size": 26} if few else {"width": alt.RelativeBandSize(0.75)}
    return alt.Chart(frame).mark_bar(stroke=theme.colour("surface"), strokeWidth=1.5, cornerRadius=4, **width).encode(
        x=alt.X("Label:O", sort=list(dict.fromkeys(frame["Label"])), title="Week starting" if weekly else None,
                axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y("Invoices:Q", title=None, axis=alt.Axis(tickMinStep=1, tickCount=5, format="d")),
        color=alt.Color("Outcome:N", scale=_scale(COLOURS), legend=None),
        order="Order:Q",
        tooltip=[alt.Tooltip("Label:O", title="Week starting" if weekly else "Day"), "Outcome:N", "Invoices:Q"],
    ).properties(height=height)
