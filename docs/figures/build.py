"""Build the README figures: self-contained HTML files with inline SVG, and a light and a dark PNG of each.

    python docs/figures/build.py                   # the HTML files (standard library only)
    python docs/figures/build.py --chrome PATH     # and the PNGs, 2x screenshots by a headless Chrome

Writes architecture, architecture-rules-qwen, cumulative, limits and reading next to this file. The second one is the
option --brain rules+qwen (docs/rules_qwen_experiment.md, addendum). cumulative reads phase2_monthly.csv: monthly
net EUR per arm, summed from the phase 2 run (docs/brain_system.md) and, for rules_qwen, from the long run in
docs/rules_qwen_experiment.md. The other numbers are from
docs/text_events_experiment.md (limits, run 2) and docs/sealed_results.md (reading).

Colours keep their meaning in every figure: blue is Qwen (dashed: without the rules' advice), orange the rules;
green, grey and red are outcomes. The architecture adds one colour per column, and an arrow has the colour of the
box it leaves.
"""

import argparse
import csv
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDTH = 960
# role: (light, dark)
THEME = {
    "surface": ("#ffffff", "#0d1117"),
    "ink": ("#1f2328", "#f0f6fc"),
    "muted": ("#59636e", "#9198a1"),
    "line": ("#818b98", "#7d8590"),
    "grid": ("#e7ebef", "#262c36"),
    "brain": ("#2370cd", "#2370cd"),
    "qwen": ("#257de0", "#338ced"),
    "rules": ("#f47230", "#e76624"),
    "right": ("#00856b", "#00876c"),
    "asked": ("#d1d9e0", "#484f58"),
    "unsafe": ("#dc3c3d", "#dc3c3d"),
}
# architecture only: panel, box, edge and heading of each column, and the orange box of the rules
COLUMNS = {
    "knows-panel": ("#e8f7f5", "#0b2220"),
    "knows-box": ("#c3ebe6", "#12433e"),
    "knows-edge": ("#1f9488", "#2fa898"),
    "knows-head": ("#0b665d", "#62d6c7"),
    "decides-panel": ("#e8f2fe", "#0d1e34"),
    "decides-box": ("#cbe1fb", "#173c68"),
    "decides-edge": ("#257de0", "#338ced"),
    "decides-head": ("#1a5cab", "#7fbbff"),
    "checks-panel": ("#f2edfd", "#1b1533"),
    "checks-box": ("#ddd1fa", "#392d6b"),
    "checks-edge": ("#8259d0", "#9d7ce6"),
    "checks-head": ("#5f35b0", "#c6abff"),
    "trades-panel": ("#fdecf4", "#2b1220"),
    "trades-box": ("#fbcfe2", "#5b213f"),
    "trades-edge": ("#d03f82", "#de5d95"),
    "trades-head": ("#9c1f5e", "#ff9fc9"),
    "rules-box": ("#fddcc6", "#5e2c11"),
    "rules-edge": ("#e05a16", "#ee7434"),
    "soft": ("#3b434c", "#cdd5de"),
}
FONTS = "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap"


def text(x, y, s, size=14, fill="muted", anchor="middle", weight=400):
    colour = fill if fill.startswith("#") else f"var(--{fill})"
    style = f'font-size="{size}" fill="{colour}" text-anchor="{anchor}" font-weight="{weight}"'
    return f'<text x="{x}" y="{y}" {style}>{s}</text>'


def rect(x, y, w, h, fill, stroke=None, rx=8, extra=""):
    edge = f' stroke="var(--{stroke})"' if stroke else ""
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="var(--{fill})"{edge}{extra}/>'


def head(title, sub):
    return [text(24, 36, title, 19, "ink", "start", 600), text(24, 60, sub, 14, "muted", "start")]


def page(slug, title, desc, h, body, theme=THEME, heads=()):
    light, dark = ("".join(f"--{k}:{v[i]};" for k, v in theme.items()) for i in (0, 1))
    marks = "".join(
        f'<marker id="{slug}-{n}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="10" markerHeight="10" '
        f'markerUnits="userSpaceOnUse" orient="auto"><path d="M 0,0.5 L 9,5 L 0,9.5 z" fill="var(--{n})"/></marker>'
        for n in heads
    )
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<link href="{FONTS}" rel="stylesheet">
<style>
:root {{ {light} }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ {dark} }} }}
:root[data-theme="dark"] {{ {dark} }}
body {{ margin: 0; background: var(--surface); }}
.diagram-container {{ width: 100%; overflow-x: auto; }}
svg {{ width: 100%; min-width: {WIDTH}px; display: block; font-family: Inter, system-ui, sans-serif; }}
</style>
</head>
<body>
<div class="diagram-container">
<svg viewBox="0 0 {WIDTH} {h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="{slug}-title {slug}-desc">
<title id="{slug}-title">{title}</title>
<desc id="{slug}-desc">{desc}</desc>
<defs>{marks}</defs>
<rect width="100%" height="100%" fill="var(--surface)"/>
{chr(10).join(body)}
</svg>
</div>
</body>
</html>
"""
    (HERE / f"{slug}.html").write_text(html)
    return slug, h


def architecture(advised=False):
    """The daily run with --brain qwen, or with --brain rules+qwen (advised): the rule also recommends at 08:30."""
    slug = "architecture-rules-qwen" if advised else "architecture"

    def node(x, y, w, h, name, subs, kind):
        focal, off = kind == "brain", kind == "off"
        if focal:
            box = rect(x, y, w, h, "brain")
        elif off:
            box = rect(x, y, w, h, "knows-panel", "knows-edge", extra=' stroke-dasharray="4,4"')
        else:
            box = rect(x, y, w, h, f"{kind}-box", f"{kind}-edge")
        size = 18 if focal else 16
        top = y + (h - (size + 20 * len(subs))) / 2 + size - 3
        ink, soft = ("#ffffff", "#ffffff") if focal else ("knows-head", "soft") if off else ("ink", "soft")
        lines = [text(x + w / 2, top + 21 + 20 * i, s, 14, soft) for i, s in enumerate(subs)]
        return "\n".join([box, text(x + w / 2, top, name, size, ink, weight=600), *lines])

    def arrow(d, kind, dash=False, width=2):
        dashed = ' stroke-dasharray="5,5"' if dash else ""
        return (
            f'<path d="{d}" fill="none" stroke="var(--{kind}-edge)" stroke-width="{width}"{dashed} '
            f'marker-end="url(#{slug}-{kind}-edge)"/>'
        )

    panels = (
        (8, 208, "What it knows", "knows"),
        (240, 240, "What decides: rules+qwen" if advised else "What decides", "decides"),
        (504, 212, "What checks", "checks"),
        (740, 212, "Where it trades", "trades"),
    )
    if advised:
        rules = [
            arrow("M 328,140 V 183", "rules"),
            text(318, 167, "advice", 13, "soft", "end"),
            arrow("M 392,186 V 143", "decides", dash=True),
            text(402, 167, "fallback", 13, "soft", "start"),
            arrow("M 464,102 H 602 Q 610,102 610,110 V 183", "rules", dash=True),
        ]
        box = node(256, 64, 208, 76, "Rules", ["08:30  suggest a strategy", "take over if late or invalid"], "rules")
        roles = "Rules suggest a strategy at 08:30, Qwen decides, and the rules take over if it is late or invalid."
    else:
        rules = [
            arrow("M 360,186 V 131", "decides", dash=True),
            arrow("M 464,96 H 602 Q 610,96 610,104 V 183", "rules", dash=True),
        ]
        box = node(256, 64, 208, 64, "Rules fallback", ["if late or invalid"], "rules")
        roles = "Rules take over if the model is late or invalid."
    body = [rect(x, 8, w, 472, f"{kind}-panel", rx=12) for x, w, _, kind in panels]
    body += [text(x + 16, 38, name, 15, f"{kind}-head", "start", 600) for x, _, name, kind in panels]
    body += [
        # the main path
        arrow("M 200,236 H 253", "knows"),
        arrow("M 464,236 H 517", "decides", width=3),
        arrow("M 700,236 H 753", "checks"),
        text(728, 224, "offers", 13, "soft"),
        arrow("M 610,286 V 341", "checks"),
        text(622, 318, "plan", 13, "soft", "start"),
        arrow("M 700,378 H 753", "checks"),
        # the brain and its tools
        arrow("M 328,286 V 341", "decides"),
        text(318, 318, "asks", 13, "soft", "end"),
        arrow("M 392,344 V 289", "decides"),
        text(402, 318, "facts", 13, "soft", "start"),
        # the rules, and the way back to the next morning
        *rules,
        arrow("M 846,286 V 341", "trades"),
        arrow("M 846,412 V 440 Q 846,448 838,448 H 120 Q 112,448 112,440 V 415", "trades", dash=True),
        text(360, 440, "next day", 13, "soft"),
        arrow("M 112,344 V 289", "knows"),
        node(24, 64, 176, 64, "Notice reader", ["tested, not connected"], "off"),
        node(
            24, 186, 176, 100, "Snapshot", ["prices and forecasts", "known power limits", "nothing from later"], "knows"
        ),
        node(24, 344, 176, 68, "Settlement", ["result, charge level"], "knows"),
        box,
        node(256, 186, 208, 100, "Qwen3.5-4B", ["08:30  how much to offer", "10:02  charge at day end"], "brain"),
        node(256, 344, 208, 68, "Planning tools", ["optimizer, history"], "decides"),
        node(520, 186, 180, 100, "Validator", ["independent code", "can veto offers", "and plans"], "checks"),
        node(520, 344, 180, 68, "Approval", ["simulated in long runs"], "checks"),
        node(756, 186, 180, 100, "aFRR auction", ["offers by 09:00", "result at 10:00"], "trades"),
        node(756, 344, 180, 68, "Day-ahead market", ["plan fixed at 12:00"], "trades"),
    ]
    return page(
        slug,
        "How one trading decision is made" + (" (rules+qwen)" if advised else ""),
        "A snapshot of what is known goes to the local language model Qwen, which asks planning tools for facts. An "
        "independent validator checks its reserve offers and its day-ahead plan, and the plan also needs an approval. "
        f"The settled day feeds the next one. {roles}",
        488,
        body,
        THEME | COLUMNS,
        [k for k in COLUMNS if k.endswith("-edge")],
    )


def cumulative():
    rows = list(csv.DictReader((HERE / "phase2_monthly.csv").open()))
    lead = {"rules": [0.0], "qwen": [0.0], "rules_qwen": [0.0]}
    for r in rows:
        for k, v in lead.items():
            v.append(v[-1] + float(r[k]) - float(r["bess"]))
    x0, x1, y0, y1, top, n = 64, 720, 372, 92, 14000, len(rows)

    def px(i):
        return round(x0 + (x1 - x0) * i / n, 1)

    def py(v):
        return round(y0 - (y0 - y1) * v / top, 1)

    title = "With the rules' advice, Qwen earns as much as the rules"
    body = head(title, "Cumulative EUR above the baseline, 546 days")
    for v in range(0, 12001, 4000):
        colour = "line" if v == 0 else "grid"
        body.append(f'<line x1="{x0}" y1="{py(v)}" x2="{x1}" y2="{py(v)}" stroke="var(--{colour})"/>')
        body.append(text(x0 - 12, py(v) + 5, f"{v // 1000}K" if v else "0", 14, anchor="end"))
    # the values are month ends, so point i is the first day of month i + 1
    for i, name in ((0, "Jan 2025"), (3, "Apr"), (6, "Jul"), (9, "Oct"), (12, "Jan 2026"), (15, "Apr"), (18, "Jul")):
        body.append(f'<line x1="{px(i)}" y1="{y0}" x2="{px(i)}" y2="{y0 + 6}" stroke="var(--line)"/>')
        body.append(text(px(i), y0 + 25, name, 14))
    arms = (
        ("rules", "rules", "", "Rules only"),
        ("qwen", "qwen", ' stroke-dasharray="7 6"', "Qwen, no advice"),
        ("rules_qwen", "qwen", "", "Qwen with advice"),
    )
    for k, colour, dash, _ in arms:
        pts = " ".join(f"{px(i)},{py(v)}" for i, v in enumerate(lead[k]))
        body.append(
            f'<polyline points="{pts}" fill="none" stroke="var(--{colour})" stroke-width="2.5" stroke-linejoin="round" '
            f'stroke-linecap="round"{dash}/>'
        )
    for k, colour, _, name in arms:
        end = lead[k][-1]
        body.append(
            f'<circle cx="{x1}" cy="{py(end)}" r="6" fill="var(--{colour})" stroke="var(--surface)" stroke-width="2"/>'
        )
        body.append(
            text(x1 + 16, py(end) + 5, f'{name} <tspan font-weight="600">+{end:,.0f}</tspan>', 16, "ink", "start")
        )
    return page(
        "cumulative",
        "Net result against the baseline",
        f"From January 2025 to June 2026 the rules end {lead['rules'][-1]:,.0f} EUR above the baseline, Qwen with the "
        f"rules' advice {lead['rules_qwen'][-1]:,.0f} EUR and Qwen without it {lead['qwen'][-1]:,.0f} EUR.",
        416,
        body,
    )


def legend(y, names):
    out, x = [], 24
    for k, name in names:
        out += [rect(x, y - 11, 14, 14, k, rx=3), text(x + 22, y + 1, name, 14, "ink", "start")]
        x += 22 + 7.4 * len(name) + 28
    return out


def split_bar(y, name, parts, x0=208, full=728):
    """One whole, split into parts with a 2 px gap; the count stands in its part."""
    total, x = sum(v for _, v in parts), x0
    out = [text(x0 - 16, y + 19, name, 15, "ink", "end")]
    for k, v in parts:
        if v:
            w = full * v / total
            out.append(rect(round(x, 1), y, round(w - 2, 1), 28, k, rx=4))
            out.append(text(round(x + (w - 2) / 2, 1), y + 19, v, 14, "ink" if k == "asked" else "#ffffff", weight=600))
            x += w
    return out


def limits():
    body = head("A power limit is easy to handle early and hard to handle late", "288 simulated runs for each row")
    body += legend(92, (("right", "Approved plan"), ("asked", "Escalated to a person")))
    body += split_bar(112, "Known before 09:00", (("right", 262), ("asked", 26)))
    body += split_bar(152, "After the auction", (("right", 22), ("asked", 266)))
    return page(
        "limits",
        "Days with a power limit",
        "Of 288 runs in which the limit is known before 09:00, 262 end with an approved plan and 26 are escalated. "
        "Of 288 in which it becomes known after the auction, 22 end with an approved plan and 266 are escalated.",
        204,
        body,
    )


def reading():
    body = head(
        "Qwen reads more messages right than simple rules, but not always safely", "Messages in the first sealed tests"
    )
    body += legend(92, (("right", "Right"), ("asked", "Asked a person without need"), ("unsafe", "Unsafe")))
    y = 130
    for group, bars in (
        ("40 outage notices", (("Rules", 27, 13, 0), ("Qwen", 31, 1, 8), ("tev1", 34, 5, 1))),
        ("18 operator notes", (("Rules", 7, 11, 0), ("Qwen", 13, 5, 0))),
    ):
        body.append(text(24, y, group, 15, "ink", "start", 600))
        for i, (name, right, asked, unsafe) in enumerate(bars):
            body += split_bar(y + 14 + 38 * i, name, (("right", right), ("asked", asked), ("unsafe", unsafe)), 96, 840)
        y += 14 + 38 * len(bars) + 26
    return page(
        "reading",
        "Reading messages on sealed test sets",
        "Of 40 outage notices, rules get 27 right and ask a person about 13; Qwen gets 31 right, asks about 1 and is "
        "unsafe in 8; tev1 gets 34 right, asks about 5 and is unsafe in 1. Of 18 operator notes, rules get 7 right "
        "and Qwen 13; the others go to a person.",
        y - 14,
        body,
    )


def shoot(chrome, slug, h):
    for theme, name in (("light", slug), ("dark", f"{slug}-dark")):
        html = (HERE / f"{slug}.html").read_text().replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">')
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "page.html"
            src.write_text(html)
            subprocess.run(
                [
                    *(chrome, "--headless", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=2"),
                    *(f"--window-size={WIDTH},{h}", "--virtual-time-budget=8000"),
                    *(f"--screenshot={HERE / name}.png", src.as_uri()),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chrome", help="path of a Chrome or chrome-headless-shell for the PNGs")
    a = ap.parse_args()
    for slug, h in (architecture(), architecture(advised=True), cumulative(), limits(), reading()):
        if a.chrome:
            shoot(a.chrome, slug, h)
