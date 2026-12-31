"""Hand-written inline SVG charts, every mark tagged with its configuration.

No charting library. Each mark carries `data-config`, so one click can
highlight the same configuration across every chart on the page, and every
number in a tooltip comes from the same dict the tables are built from.
"""

import html
from typing import Callable

INK = "#16292d"
MUTED = "#52666a"

FAMILY_COLOUR = {
    "baseline": INK,
    "prompt": "#0f6e7a",
    "temperature": "#5fa3ac",
    "model": "#1c7a43",
    "retrieval": "#b3261e",
    "agentic": "#b4550a",
}


def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def _frame(w: int, h: int, title: str, body: str, cid: str) -> str:
    return f"""<figure class="chart" id="{cid}">
<svg viewBox="0 0 {w} {h}" role="img" preserveAspectRatio="xMidYMid meet">
<text class="ctitle" x="0" y="14">{esc(title)}</text>
{body}
</svg>
</figure>"""


def hbar(
    cid: str,
    title: str,
    items: list[tuple[str, float]],
    family: Callable[[str], str],
    tip: Callable[[str], str],
    fmt: str = "{:.3f}",
    rule: float | None = None,
    xmax: float | None = None,
    label_w: int = 132,
) -> str:
    """Horizontal bars, one per configuration, tallest last."""
    n = len(items)
    row = 17
    top = 28
    h = top + n * row + 16
    w = 620
    plot_l = label_w
    plot_r = w - 54
    hi = xmax if xmax is not None else max(v for _, v in items) * 1.08
    out = []
    if rule is not None:
        x = plot_l + (rule / hi) * (plot_r - plot_l)
        out.append(
            f'<line class="rule" x1="{x:.1f}" y1="{top - 4}" x2="{x:.1f}" y2="{top + n * row}"/>'
        )
    for i, (name, v) in enumerate(items):
        y = top + i * row
        bw = max(1.0, (v / hi) * (plot_r - plot_l))
        out.append(
            f'<g class="mark" data-config="{esc(name)}" data-tip="{esc(tip(name))}">'
            f'<rect class="hit" x="0" y="{y}" width="{w}" height="{row}"/>'
            f'<text class="blab" x="{plot_l - 6}" y="{y + row - 5}">{esc(name)}</text>'
            f'<rect class="bar" x="{plot_l}" y="{y + 2.5}" width="{bw:.1f}" height="{row - 6}"'
            f' fill="{FAMILY_COLOUR[family(name)]}"/>'
            f'<text class="bval" x="{plot_l + bw + 5:.1f}" y="{y + row - 5}">{fmt.format(v)}</text>'
            f"</g>"
        )
    return _frame(w, h, title, "\n".join(out), cid)


def dotci(
    cid: str,
    title: str,
    items: list[tuple[str, float, float, float, bool]],
    tip: Callable[[str], str],
    label_w: int = 132,
) -> str:
    """A difference per configuration with its confidence interval."""
    n = len(items)
    row = 17
    top = 28
    h = top + n * row + 26
    w = 620
    plot_l = label_w
    plot_r = w - 68
    lo = min(min(a, b) for _, _, a, b, _ in items)
    hi = max(max(a, b) for _, _, a, b, _ in items)
    pad = (hi - lo) * 0.06 or 0.01
    lo, hi = lo - pad, hi + pad

    def sx(v: float) -> float:
        return plot_l + (v - lo) / (hi - lo) * (plot_r - plot_l)

    out = [
        f'<line class="zero" x1="{sx(0):.1f}" y1="{top - 4}" x2="{sx(0):.1f}" y2="{top + n * row}"/>',
        f'<text class="axlab" x="{sx(0):.1f}" y="{top + n * row + 15}">0</text>',
    ]
    for i, (name, d, cl, ch, sep) in enumerate(items):
        y = top + i * row + row / 2
        col = "#b3261e" if sep else MUTED
        out.append(
            f'<g class="mark{" sepyes" if sep else ""}" data-config="{esc(name)}" data-tip="{esc(tip(name))}">'
            f'<rect class="hit" x="0" y="{y - row / 2:.1f}" width="{w}" height="{row}"/>'
            f'<text class="blab" x="{plot_l - 6}" y="{y + 3.5:.1f}">{esc(name)}</text>'
            f'<line class="ci" x1="{sx(cl):.1f}" y1="{y:.1f}" x2="{sx(ch):.1f}" y2="{y:.1f}" stroke="{col}"/>'
            f'<line class="cap" x1="{sx(cl):.1f}" y1="{y - 3:.1f}" x2="{sx(cl):.1f}" y2="{y + 3:.1f}" stroke="{col}"/>'
            f'<line class="cap" x1="{sx(ch):.1f}" y1="{y - 3:.1f}" x2="{sx(ch):.1f}" y2="{y + 3:.1f}" stroke="{col}"/>'
            f'<circle class="dot" cx="{sx(d):.1f}" cy="{y:.1f}" r="3.4" fill="{col}"/>'
            f'<text class="bval" x="{plot_r + 6}" y="{y + 3.5:.1f}">{d:+.3f}</text>'
            f"</g>"
        )
    return _frame(w, h, title, "\n".join(out), cid)


def groupbar(
    cid: str,
    title: str,
    groups: list[str],
    series: list[tuple[str, str, list[float]]],
    tip: Callable[[str], str],
) -> str:
    """Grouped bars: one group per question type, one bar per configuration."""
    w, h = 620, 250
    top, bottom = 28, 44
    plot_l, plot_r = 34, w - 8
    gw = (plot_r - plot_l) / len(groups)
    bw = gw * 0.78 / len(series)
    out = []
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = h - bottom - t * (h - bottom - top)
        out.append(
            f'<line class="grid" x1="{plot_l}" y1="{y:.1f}" x2="{plot_r}" y2="{y:.1f}"/>'
        )
        out.append(
            f'<text class="axlab" x="{plot_l - 6}" y="{y + 3:.1f}" text-anchor="end">{t:.2f}</text>'
        )
    for gi, g in enumerate(groups):
        gx = plot_l + gi * gw
        out.append(
            f'<text class="glab" x="{gx + gw / 2:.1f}" y="{h - bottom + 16}">{esc(g)}</text>'
        )
        for si, (name, col, vals) in enumerate(series):
            v = vals[gi]
            bh = v * (h - bottom - top)
            x = gx + gw * 0.11 + si * bw
            y = h - bottom - bh
            out.append(
                f'<g class="mark" data-config="{esc(name)}" data-tip="{esc(tip(name))}">'
                f'<rect class="bar" x="{x:.1f}" y="{y:.1f}" width="{bw - 1.4:.1f}" height="{bh:.1f}" fill="{col}"/>'
                f'<text class="gval" x="{x + (bw - 1.4) / 2:.1f}" y="{y - 3:.1f}">{v:.2f}</text>'
                f"</g>"
            )
    return _frame(w, h, title, "\n".join(out), cid)


def scatter(
    cid: str,
    title: str,
    pts: list[tuple[str, float, float]],
    family: Callable[[str], str],
    tip: Callable[[str], str],
    xlabel: str,
    ylabel: str,
) -> str:
    """Cost against quality, cost on a log axis."""
    import math

    w, h = 620, 300
    top, bottom, left, right = 28, 42, 46, 14
    xs = [math.log10(x) for _, x, _ in pts]
    ys = [y for _, _, y in pts]
    x0, x1 = min(xs) - 0.12, max(xs) + 0.12
    y0, y1 = min(ys) - 0.02, max(ys) + 0.02
    out = []
    dec = range(int(math.floor(x0)), int(math.ceil(x1)) + 1)
    for d in dec:
        if not (x0 <= d <= x1):
            continue
        x = left + (d - x0) / (x1 - x0) * (w - left - right)
        out.append(
            f'<line class="grid" x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{h - bottom}"/>'
        )
        out.append(
            f'<text class="axlab" x="{x:.1f}" y="{h - bottom + 14}" text-anchor="middle">${10.0**d:g}</text>'
        )
    for name, xv, yv in pts:
        px = left + (math.log10(xv) - x0) / (x1 - x0) * (w - left - right)
        py = h - bottom - (yv - y0) / (y1 - y0) * (h - bottom - top)
        out.append(
            f'<g class="mark" data-config="{esc(name)}" data-tip="{esc(tip(name))}">'
            f'<circle class="pt" cx="{px:.1f}" cy="{py:.1f}" r="4.6" fill="{FAMILY_COLOUR[family(name)]}"/>'
            f'<text class="plab" x="{px + 7:.1f}" y="{py + 3:.1f}">{esc(name)}</text>'
            f"</g>"
        )
    out.append(
        f'<text class="axtitle" x="{w / 2:.0f}" y="{h - 6}" text-anchor="middle">{esc(xlabel)}</text>'
    )
    out.append(
        f'<text class="axtitle" transform="translate(11,{(h - bottom + top) / 2:.0f}) rotate(-90)" text-anchor="middle">{esc(ylabel)}</text>'
    )
    return _frame(w, h, title, "\n".join(out), cid)
