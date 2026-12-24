"""Build the README figures as self-contained HTML files with inline SVG (standard library only).

    python docs/figures/build.py

Writes architecture.html, cumulative.html and sealed.html next to this file. The PNGs in the README are 2x
screenshots of these pages. cumulative.html reads phase2_monthly.csv: monthly net EUR per arm, summed from the
phase 2 run (docs/brain_system.md).
"""

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAPER, INK, MUTED, SOFT, ACCENT, SAGE, BLUE = (
    "#f5f5f5",
    "#2d3142",
    "#4f5d75",
    "#5a6580",
    "#bf4520",
    "#7c8f6f",
    "#5e7a9b",
)
SANS, MONO = "'Geist', system-ui, sans-serif", "'Geist Mono', ui-monospace, monospace"
FONTS = "https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500&display=swap"


def text(x, y, s, size=12, fill=INK, font=SANS, anchor="middle", weight=400):
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-family="{font}" '
        f'text-anchor="{anchor}" font-weight="{weight}">{s}</text>'
    )


def page(slug, title, desc, w, h, body):
    marks = "".join(
        f'<marker id="{slug}-{n}" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{c}"/></marker>'
        for n, c in (("arrow", MUTED), ("arrow-accent", ACCENT))
    )
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<link href="{FONTS}" rel="stylesheet">
<style>
body {{ margin: 0; background: {PAPER}; }}
.diagram-container {{ width: 100%; overflow-x: auto; }}
svg {{ width: 100%; min-width: {w}px; display: block; }}
</style>
</head>
<body>
<div class="diagram-container">
<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="{slug}-title {slug}-desc">
<title id="{slug}-title">{title}</title>
<desc id="{slug}-desc">{desc}</desc>
<defs>{marks}</defs>
<rect width="100%" height="100%" fill="{PAPER}"/>
{body}
</svg>
</div>
</body>
</html>
"""
    (HERE / f"{slug}.html").write_text(html)


def node(x, y, w, h, name, subs, focal=False, off=False):
    fill, stroke = ("rgba(191,69,32,0.08)", ACCENT) if focal else (PAPER, SOFT) if off else ("#ffffff", MUTED)
    line = f'stroke="{stroke}" stroke-width="1"' + (' stroke-dasharray="2,3"' if off else "")
    top = y + h / 2 + 5 - 8 * len(subs)
    out = [
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{PAPER}"/>',
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" {line}/>',
        text(x + w / 2, top, name, 15, SOFT if off else INK, weight=600),
    ]
    out += [text(x + w / 2, top + 17 + 15 * i, s, 11, MUTED, MONO) for i, s in enumerate(subs)]
    return "\n".join(out)


def architecture():
    s = "architecture"

    def arrow(d, accent=False, dash=False):
        c, m = (ACCENT, "arrow-accent") if accent else (MUTED, "arrow")
        dashed = ' stroke-dasharray="5,4"' if dash else ""
        return f'<path d="{d}" fill="none" stroke="{c}" stroke-width="1.3"{dashed} marker-end="url(#{s}-{m})"/>'

    def label(x, y, t, anchor="middle"):
        return text(x, y, t, 10, SOFT, MONO, anchor)

    body = [
        f'<rect x="692" y="136" width="244" height="236" rx="8" fill="rgba(45,49,66,0.03)" '
        f'stroke="{MUTED}" stroke-width="0.8" stroke-dasharray="4,4"/>',
        text(704, 153, "SAFETY CHECKS", 10, SOFT, MONO, "start"),
        arrow("M 184,200 H 230"),
        arrow("M 392,200 H 438"),
        arrow("M 632,188 H 718", accent=True),
        label(662, 178, "DECISION"),
        arrow("M 352,232 V 368 Q 352,376 360,376 H 664 Q 672,376 672,368 V 222 Q 672,214 680,214 H 718"),
        arrow("M 536,376 V 354"),
        label(396, 368, "POWER LIMITS"),
        arrow("M 536,160 V 98", dash=True),
        label(546, 133, "LATE / INVALID", "start"),
        arrow("M 632,68 H 812 Q 820,68 820,76 V 166", dash=True),
        arrow("M 504,240 V 294"),
        label(494, 271, "ASK", "end"),
        arrow("M 568,296 V 242"),
        label(578, 271, "FACTS", "start"),
        arrow("M 744,232 V 398"),
        label(737, 264, "OFFERS", "end"),
        arrow("M 848,232 V 286"),
        label(856, 264, "DA PLAN", "start"),
        arrow("M 848,352 V 398"),
        arrow("M 720,428 H 634"),
        label(676, 412, "AWARDS"),
        arrow("M 440,428 H 320 Q 312,428 312,420 V 234", dash=True),
        label(302, 340, "NEXT DAY", "end"),
        node(40, 168, 144, 64, "Inputs", ["prices, forecasts", "power limits"]),
        node(232, 168, 160, 64, "As-of snapshot", ["only what was", "known at the time"]),
        node(440, 40, 192, 56, "Rules fallback", ["deterministic choice"]),
        node(440, 160, 192, 80, "LLM brain", ["Qwen3.5-4B, local", "investigate, decide"], focal=True),
        node(440, 296, 192, 56, "Plant tools", ["optimizer, history"]),
        node(720, 168, 200, 64, "Validator", ["independent code", "can veto offers and plans"]),
        node(776, 288, 144, 64, "Approval", ["simulated in", "long runs"]),
        node(720, 400, 200, 56, "Market gates", ["simulated exchange"]),
        node(440, 400, 192, 56, "Settlement ledger", ["replayed delivery"]),
        node(40, 296, 144, 64, "Notice reader", ["reads messages,", "not safe enough"], off=True),
        f'<line x1="40" y1="488" x2="920" y2="488" stroke="{MUTED}" stroke-opacity="0.25"/>',
        f'<rect x="40" y="504" width="16" height="10" rx="2" fill="rgba(191,69,32,0.08)" stroke="{ACCENT}"/>',
        text(64, 513, "language model", 11, MUTED, SANS, "start"),
        f'<rect x="184" y="504" width="16" height="10" rx="2" fill="#ffffff" stroke="{MUTED}"/>',
        text(208, 513, "deterministic code", 11, MUTED, SANS, "start"),
        f'<line x1="344" y1="509" x2="372" y2="509" stroke="{MUTED}" stroke-width="1.3" stroke-dasharray="5,4"/>',
        text(380, 513, "fallback or next-day feedback", 11, MUTED, SANS, "start"),
        f'<rect x="560" y="504" width="16" height="10" rx="2" fill="{PAPER}" stroke="{SOFT}" stroke-dasharray="2,2"/>',
        text(584, 513, "tested, not connected", 11, MUTED, SANS, "start"),
    ]
    page(
        s,
        "How one trading decision is made",
        "A local language model asks deterministic plant tools for facts and decides. Known power limits reach the "
        "tools and the independent validator directly. The validator checks reserve offers and the day-ahead plan; the "
        "plan also needs an approval. A notice reader was tested but is not connected.",
        960,
        536,
        "\n".join(body),
    )


def cumulative():
    rows = list(csv.DictReader((HERE / "phase2_monthly.csv").open()))
    lead = {"rules": [0.0], "qwen": [0.0]}
    for r in rows:
        for k, v in lead.items():
            v.append(v[-1] + float(r[k]) - float(r["bess"]))
    x0, x1, y0, y1, top = 80, 836, 340, 60, 14000
    n = len(rows)

    def px(i):
        return round(x0 + (x1 - x0) * i / n, 1)

    def py(v):
        return round(y0 - (y0 - y1) * v / top, 1)

    body = [text(x0, 32, "Cumulative net result compared with the bess baseline (EUR)", 15, anchor="start", weight=600)]
    for v in range(0, top + 1, 2000):
        body.append(f'<line x1="{x0}" y1="{py(v)}" x2="{x1}" y2="{py(v)}" stroke="{MUTED}" stroke-opacity="0.16"/>')
        body.append(text(x0 - 10, py(v) + 4, f"{v:,}", 11, MUTED, MONO, "end"))
    names = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    for i in range(1, n + 1, 1):
        if i % 3 == 0:
            y, m = rows[i - 1]["month"].split("-")
            body.append(text(px(i), y0 + 22, f"{names[int(m) - 1]} {y}", 11, MUTED, MONO))
    body.append(f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y0}" stroke="{INK}" stroke-width="1.6"/>')
    for k, c, w in (("rules", BLUE, 1.6), ("qwen", ACCENT, 2.2)):
        pts = " ".join(f"{px(i)},{py(v)}" for i, v in enumerate(lead[k]))
        body.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="{w}" stroke-linejoin="round"/>')
    r_end, q_end = lead["rules"][-1], lead["qwen"][-1]
    body += [
        text(x1 + 10, py(r_end) + 4, f"Rules +{r_end:,.0f}", 12, BLUE, anchor="start", weight=600),
        text(x1 + 10, py(q_end) - 10, f"Qwen +{q_end:,.0f}", 12, ACCENT, anchor="start", weight=600),
        text(x1 + 10, y0 + 5, "bess = 0", 12, INK, anchor="start", weight=600),
        text(x0, 396, "546 delivery days, 1 MW / 2 MWh battery. Development data.", 11, MUTED, anchor="start"),
    ]
    page(
        "cumulative",
        "Cumulative net result against the baseline",
        f"Over 18 months the rules brain ends {r_end:,.0f} EUR above the bess baseline and the Qwen brain "
        f"{q_end:,.0f} EUR above it.",
        960,
        412,
        "\n".join(body),
    )


def sealed():
    groups = [
        ("Outage notices (40)", [("Rules", 27, 40, BLUE), ("Qwen3.5-4B", 31, 40, ACCENT), ("tev1:4b", 34, 40, SAGE)]),
        ("Operator form notes (18)", [("Rules", 7, 18, BLUE), ("Qwen3.5-4B", 13, 18, ACCENT)]),
    ]
    x0, full = 240, 600
    body = [text(40, 32, "Correct answers on sealed test sets (%)", 15, anchor="start", weight=600)]
    y = 64
    for name, bars in groups:
        body.append(text(40, y + 12, name, 12, INK, anchor="start", weight=600))
        y += 24
        for who, ok, total, c in bars:
            w = round(full * ok / total, 1)
            body += [
                text(x0 - 12, y + 16, who, 12, MUTED, anchor="end"),
                f'<rect x="{x0}" y="{y}" width="{full}" height="22" fill="rgba(45,49,66,0.05)"/>',
                f'<rect x="{x0}" y="{y}" width="{w}" height="22" fill="{c}"/>',
                text(x0 + full + 12, y + 16, f"{100 * ok / total:.0f} %  ({ok}/{total})", 12, INK, MONO, "start"),
            ]
            y += 30
        y += 14
    page(
        "sealed",
        "Reading accuracy on sealed test sets",
        "Of 40 sealed notices, rules get 27 right, Qwen 31, tev1 34; of 18 form notes, rules get 7 and Qwen 13.",
        960,
        y,
        "\n".join(body),
    )


if __name__ == "__main__":
    architecture()
    cumulative()
    sealed()
