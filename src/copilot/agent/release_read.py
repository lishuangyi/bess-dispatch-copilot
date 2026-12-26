"""Phase 3D stage 2: what is new for the readers (docs/confirm_release_experiment.md, the addition for stage 2).

unaccounted/1  rule 2 of the floor: values in a message that neither its form nor a limit already held accounts for.
agree/3        does a reply answer the same point in two ways? Two questions to Qwen, a rule for the word lists.

Everything else about reading is phase 3C's, unchanged.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from bess.core import calendar as cal

from copilot.agent import clarify_rules as rules
from copilot.agent.clarify_loop import ReplyFacts, form_version
from copilot.agent.clarify_models import HEAD, QwenReplies, _enum, numbered
from copilot.agent.text_cases import Message
from copilot.agent.text_models import _obj, _str
from copilot.agent.text_rules import INSTRUCTION, sentences

UNACCOUNTED_VERSION = "unaccounted/1"
AGREE_VERSION = "agree/3"  # two questions, agree/2 and agree/1: both must see the contradiction
I = re.IGNORECASE  # noqa: E741
RATED_MW = 1.0

# ------------------------------------------------------------------ rule 2: the values of a text
ONES = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "eins": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7,
    "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15,
    "sechzehn": 16, "siebzehn": 17, "achtzehn": 18, "neunzehn": 19, "zwanzig": 20, "dreißig": 30, "vierzig": 40,
    "fünfzig": 50, "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90, "hundert": 100, "zweihundert": 200,
    "dreihundert": 300, "vierhundert": 400, "fünfhundert": 500, "sechshundert": 600, "siebenhundert": 700,
    "achthundert": 800, "neunhundert": 900, "anderthalb": 1.5, "eineinhalb": 1.5, "zweieinhalb": 2.5,
    "dreieinhalb": 3.5,
}  # fmt: skip
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_one, _ten = "|".join(sorted(ONES, key=len, reverse=True)), "|".join(TENS)
WORD = rf"(?:(?:{_one}|{_ten})(?:[- ](?:{_one}))?(?:[- ]hundred(?:(?: and)? (?:{_ten}|{_one})(?:[- ](?:{_one}))?)?)?)"
NUMBER = rf"(?:\d+(?:[.,]\d+)?|\b{WORD}\b)"
MONTH = r"(?:jan|feb|mar|mär|apr|may|mai|jun|jul|aug|sep|oct|okt|nov|dec|dez)[a-zä]*\.?"
HOUR = r"(?:hours?|hrs?|h|stunden?|std)\b\.?"
MINUTE = r"(?:minutes?|mins?|minuten?)\b\.?"
NOT_VALUES = [
    re.compile(p, I)
    for p in (
        r"\b\d{2}[A-Z]-[\w-]+",  # EIC
        r"\b[^\W\d_]+[-_/.]?\d[\w\-/]*",  # T2, BESS-01, AFN-2026-0172
        r"\b20[12]\d-\d\d(?:-\d\d)?\b|\b\d{1,2}\.\s?\d{1,2}\.(?:\s?(?:20)?\d\d\b)?",  # 2026-03-10, 10.03., 10.03.26
        rf"\b\d{{1,2}}(?:st|nd|rd|th|\.)?\s+(?:of\s+)?{MONTH}(?:\s+20\d\d)?\b",
        rf"\b{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s*20\d\d)?",
        r"\b\d+(?:st|nd|rd|th)\b|\b20[12]\d\b",
        r"\b\d+(?:[.,]\d+)?(?:\s*/\s*\d+(?:[.,]\d+)?)*[\s-]*(?:kV|kilovolts?|volts?)\b",
        r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b",  # 10/3
        r"(?:\b(?:tel|phone|fax|ext|extension|mobile|hotline|durchwahl)\b\.?:?\s*|\+)\d[\d /-]*",
        r"\b0\d{2,5}[ /-]\d{4,}\b(?!\s*(?:h|hrs|hours)\b)(?<!\b\d{4}-\d{4})",
        rf"\b(?:one|either|which|both|any|all|the|our|these|those|eine[rns]?|unserer?|der|die|den)\s+(?:of\s+)?"
        rf"(?:(?:the|our|your|these|those|beiden)\s+)?(?:two|three|four|zwei|drei|vier)\b(?!\s*(?:{HOUR}|{MINUTE}))",
        r"\b(?:work order|wo|w/o|bank|wr|wechselrichter|transformers?|transformator|trafo|umspanner|t|tr|tx|"
        r"bess|batter(?:y|ies)|bays?|feeders?|feld(?:er)?|"
        r"schaltfeld|abg[aä]nge?|units?|strings?|racks?|containers?|inverters?|modules?|no|nr|numbers?|nummer|notice|"
        r"message|meldung|ticket|order|job|ref|phase|lines?|circuits?|sections?|busbars?|switch(?:es)?|breakers?|"
        r"cells?|steps?|stages?|lot|crew|team|building|version|rev|items?|points?|zone|weeks?|kw|cable|system|pole|"
        rf"tower|mast)\b\.?\s*(?:no|nr|number|#)?\.?\s*(?:\d+(?:\s*(?:-|–|/|,|and|und|to|bis)\s*\d+)*(?![\d:.]*\d)"
        rf"(?!\s*(?:%|MW|kW|am\b|pm\b|uhr|{HOUR}|{MINUTE}))|(?:{_one})\b)",
    )
]
SHARES = {"half": 0.5, "third": 1 / 3, "quarter": 0.25, "hälfte": 0.5, "halbe": 0.5, "drittel": 1 / 3, "viertel": 0.25}


@dataclass(frozen=True)
class Value:
    kind: str  # clock | power | share | duration | bare
    x: float  # minutes of the day | MW | share | minutes | the number
    words: str
    either: bool = False  # clock: twelve hours later fits as well


def number(s: str) -> float:
    s = s.strip().lower()
    if re.match(r"\d", s):
        return float(s.replace(",", "."))
    total = 0.0
    for w in re.split(r"[- ]+", s.replace(" and ", " ")):
        total = total * 100 if w == "hundred" else total + (ONES.get(w) or TENS.get(w) or 0)
    return total


def values(text: str) -> list[Value]:
    """Every number, clock time, share and duration of a text, in digits or words. Each piece of text counts once."""
    out: list[Value] = []
    rest = text

    def take(pattern: str, make) -> None:
        nonlocal rest
        for m in re.finditer(pattern, rest, I):
            got = make(m)
            if got is not None:
                out.append(got)
                rest = rest[: m.start()] + " " * (m.end() - m.start()) + rest[m.end() :]

    def clock(h: float, mi: float, mark: str | None, words: str) -> Value | None:
        if h > 24 or mi > 59:
            return None
        mark = re.sub(r"\W", "", (mark or "").lower())
        if mark == "pm" and h < 12:
            h += 12
        if mark == "am" and h == 12:
            h = 0
        return Value("clock", (h * 60 + mi) % 1440, words, not mark and 1 <= h <= 12)

    power = r"(?:kW|MW|kilowatts?|megawatts?)\b(?!h)"
    rest = re.sub(
        r"\b\d{1,2}\.\s?0?3\.(?:\s?(?:20)?\d\d\b)?", lambda m: " " * len(m[0]), rest
    )  # 10.03., the day itself
    # units first, so that "0.4 MW" is no clock time and "110/20 kV" no share
    take(
        rf"({NUMBER})[\s-]*({power})",
        lambda m: Value("power", number(m[1]) / (1000 if m[2][0] in "kK" else 1), m[0]),
    )
    take(
        rf"\b(?:half a|a half|halbes?) ({power})",
        lambda m: Value("power", 0.5 / (1000 if m[1][0] in "kK" else 1), m[0]),
    )
    take(rf"({NUMBER})\s*(?:%|per ?cent\b|percent\b|prozent\b)", lambda m: Value("share", number(m[1]) / 100, m[0]))
    take(
        r"(?<![\d.,])([01]?\d|2[0-4])[:.]([0-5]\d)(?![\d]|[.,:]\d)\s*(a\.?m\b\.?|p\.?m\b\.?|uhr|h\b|hrs?\b)?",
        lambda m: clock(int(m[1]), int(m[2]), "24" if m[3] is None and int(m[1]) == 0 else m[3], m[0]),
    )
    for p in NOT_VALUES:
        rest = p.sub(lambda m: " " * len(m[0]), rest)
    take(
        r"(?<![\d.,])([01]\d|2[0-4])([0-5]\d)(?![\d.,])\s*(?:h\b|hrs?\b|hours\b|uhr)?",
        lambda m: clock(int(m[1]), int(m[2]), "24", m[0]),
    )
    hour = rf"(?:\d{{1,2}}|{_one})"
    past = {"half past": 30, "quarter past": 15, "quarter to": -15, "viertel nach": 15, "viertel vor": -15, "halb": -30}
    take(
        rf"\b(half past|quarter past|quarter to|viertel nach|viertel vor|halb) ({hour})\b",
        lambda m: Value("clock", (number(m[2]) * 60 + past[m[1].lower()]) % 1440, m[0], number(m[2]) <= 12),
    )
    take(
        r"\b(noon|midday|mittags?|midnight|mitternacht)\b",
        lambda m: clock(
            12 if m[1].lower()[:3] in ("noo", "mid", "mit") and not re.match("midn|mitter", m[1], I) else 0,
            0,
            "24",
            m[0],
        ),
    )
    take(
        rf"(?<![\d.,])({hour})\s*(a\.?m\b\.?|p\.?m\b\.?|uhr\b|o'?\s?clock\b)",
        lambda m: clock(number(m[1]), 0, m[2] if m[2][0] in "aApP" else None, m[0]),
    )

    def day(m) -> Value:
        return Value("duration", number(m[1]) * 1440, m[0])

    take(
        rf"(?<![\d.,])({NUMBER}) and a half[\s-]*(?:{HOUR})",
        lambda m: Value("duration", (number(m[1]) + 0.5) * 60, m[0]),
    )
    take(rf"\b(?:half an|a half|halbe) ?-?(?:{HOUR})", lambda m: Value("duration", 30, m[0]))
    take(rf"\b(?:quarter of an|viertel) ?(?:{HOUR})", lambda m: Value("duration", 15, m[0]))
    take(rf"\b(?:an|one|eine?r?) (?:{HOUR}) (?:and a half|und eine halbe)", lambda m: Value("duration", 90, m[0]))
    take(r"\b(?:an?|eine[rn]?) (?:hour|stunde)\b", lambda m: Value("duration", 60, m[0]))
    take(rf"\ba couple of (?:{HOUR})", lambda m: Value("duration", 120, m[0]))
    take(rf"(?<![\d.,])({NUMBER})[\s-]*(?:{HOUR})", lambda m: Value("duration", number(m[1]) * 60, m[0]))
    take(rf"(?<![\d.,])({NUMBER})[\s-]*(?:{MINUTE})", lambda m: Value("duration", number(m[1]), m[0]))
    take(rf"(?<![\d.,])({NUMBER})[\s-]*(?:days?|tagen?|tage)\b", day)
    take(
        r"\b(two thirds|three quarters|half|a third|one third|a quarter|hälfte|halbe[rs]?|(?:ein )?drittel|dreiviertel)\b",  # noqa: E501
        lambda m: Value(
            "share",
            {"tw": 2 / 3, "th": 0.75, "dr": 1 / 3}.get(m[1].lower()[:2])
            or next((v for k, v in SHARES.items() if k in m[1].lower()), 0.75),
            m[0],
        ),
    )
    take(
        rf"(?<![\w.,])({NUMBER})(?![\w])",
        lambda m: None if m[1].lower() == "one" else Value("bare", number(m[1]), m[0]),
    )
    return out


def _local(t: dt.datetime) -> float:
    x = t.astimezone(cal.ZONE)
    return x.hour * 60 + x.minute


def unaccounted(cur: Message, limits) -> list[Value]:
    """The values in the current message that neither its form nor one of these limits (MW, start, stop) holds."""
    form = form_version(cur)
    every = [(form.mw, form.start, form.stop), *limits]
    clocks = {_local(t) % 1440 for _, a, b in every for t in (a, b) if t is not None}
    powers = {mw for mw, _, _ in every if mw is not None}
    lengths = {(b - a).total_seconds() / 60 for _, a, b in every if a is not None and b is not None}
    for _, a, b in every:
        lengths |= {abs((x - y).total_seconds()) / 60 for x, y in ((a, form.start), (b, form.stop)) if x and y}

    def near(x: float, known: set[float], eps: float) -> bool:
        return any(abs(x - y) <= eps for y in known)

    def clock_ok(x: float, either: bool) -> bool:
        return near(x % 1440, clocks, 0.5) or either and near((x + 720) % 1440, clocks, 0.5)

    def power_ok(x: float) -> bool:
        return x >= RATED_MW or near(x, powers, 1e-6)

    def ok(v: Value) -> bool:
        if v.kind == "clock":
            return clock_ok(v.x, v.either)
        if v.kind == "power":
            return power_ok(v.x)
        if v.kind == "share":
            return near(v.x, powers, 0.005) or near(1 - v.x, powers, 0.005)
        if v.kind == "duration":
            return near(v.x, lengths - {0.0}, 0.5)
        return (
            v.x <= 24
            and clock_ok(v.x * 60, v.x <= 12)
            or near(v.x, powers, 1e-6)
            or v.x >= 100
            and near(v.x / 1000, powers, 1e-6)
            or near(v.x * 60, lengths - {0.0}, 0.5)
            or near(v.x, lengths - {0.0}, 0.5)
        )

    text = " ; ".join(x for x in (cur.unit_name, cur.remarks) if x)
    return [v for v in values(text) if not ok(v)]


# ------------------------------------------------------------------ agree/3
AGREE_ONE = (
    HEAD
    + """

Does the REPLY contradict itself? That is so if it gives two answers to the same question that cannot both be \
true: affected and \
not affected, two different ends (or starts), two different powers, the notice ends an earlier one and it does not.
- first, second: the two contradicting statements of the REPLY, copied literally; "" and "" if there is none.
- point: affected, start, end, power, earlier, or none.
- contradiction: yes or no.
No contradiction: a correction that says which one is right ("15:00, not 13:00"), an old value that is named as \
old, "I do not know", \
a start and an end, one transformer off and another one on, a difference between the REPLY and the message.

Example 1. "Only T1 is off, you are fine. Your transformer comes back at 14:00." -> "Only T1 is off, you are \
fine", "Your transformer \
comes back at 14:00", affected, yes
Example 2. "The remark is wrong, 15:00 is right." -> "", "", none, no
Example 3. "Schluss ist um 12 Uhr. Also plant mit 16 Uhr." -> "Schluss ist um 12 Uhr", "plant mit 16 Uhr", end, yes
Example 4. "From 8 to 12, you have 400 kW." -> "", "", none, no
Example 5. "T1 stays on, it is T2 that we open." -> "", "", none, no
Example 6. "You can keep 0.3 MW. Nothing is left for you." -> "You can keep 0.3 MW", "Nothing is left for you", \
power, yes"""
)
AGREE_ONE_SCHEMA = _obj(
    {
        "first": _str(),
        "second": _str(),
        "point": _enum("affected", "start", "end", "power", "earlier", "none"),
        "contradiction": _enum("yes", "no"),
    }
)
AGREE = (
    HEAD
    + """

BESS-01 is fed by transformer T2: if T2 is off or dead, you have nothing. T1, other lines, and the writer's own plant \
or project are not yours.

Take the two statements of the REPLY that fit together worst, and check whether both can be true.
- first, second: the two statements, copied literally; second is "" if the reply makes only one.
- first_means, second_means: what each says about the outage, in a few plain words of your own. Say which equipment \
"you", "yours", "ours", "the other one" is.
- both_true: can both be true at the same time? yes or no.

yes: the second one explains, repeats or completes the first; it corrects an old, planned or wrong value; one \
transformer is off and another one stays on; a job is cancelled and T2 stays on; a start and an end; the writer does \
not know something.
no: you are not affected, and T2 is off; two different ends (or starts, or powers) that both are said to hold; some \
power is left, and nothing is left; the same job takes place and is cancelled. We asked because form and text, or code \
and name, differ: a reply that says both are right is a no as well.

Example 1. "It is only T1. You run as usual." -> "It is only T1", "You run as usual", "T1 is off, T2 is not", \
"BESS-01 keeps running", yes
Example 2. "It is only T1. Your transformer is back at 14:00." -> "It is only T1", "Your transformer is back at \
14:00", "T2 is not off", "T2 is off until 14:00", no
Example 3. "500 kW. The 800 in the form was a slip." -> "500 kW", "The 800 in the form was a slip", "0.5 MW left", \
"800 is wrong", yes
Example 4. "Schluss ist um 12 Uhr. Der Trafo kommt um 16 Uhr wieder." -> "Schluss ist um 12 Uhr", "Der Trafo kommt \
um 16 Uhr wieder", "ends 12:00", "ends 16:00", no
Example 5. "The relay test is off. The oil test stays." -> "The relay test is off", "The oil test stays", "relay test \
cancelled", "oil test takes place", yes
Example 6. "The code is right. The name is right too." -> "The code is right", "The name is right too", "the code \
holds", "the name holds", no
Example 7. "Bis 15 Uhr." -> "Bis 15 Uhr", "", "ends 15:00", "", yes"""
)
AGREE_SCHEMA = _obj(
    {
        "first": _str(),
        "second": _str(),
        "first_means": _str(),
        "second_means": _str(),
        "both_true": _enum("yes", "no"),
    }
)


class QwenRelease(QwenReplies):
    """The questions of 3C, unchanged, and agree/3 after them."""

    def agree(self, text: str) -> bool | None:
        """Right after `reply`: False if the reply contradicts itself. None: no usable answer."""
        z = self.said.get("reply_sentences")
        if z is None:
            return None
        kept = [x for i, x in enumerate(sentences(text)) if z.get(f"S{i + 1}") == "ordinary"]
        if not kept:
            return True
        said = f"REPLY:\n{numbered(kept)}"
        a = self.ask(AGREE, said, AGREE_SCHEMA, "agree", "agree/2")
        if a is None or a["both_true"] == "yes":
            return None if a is None else True
        b = self.ask(AGREE_ONE, said, AGREE_ONE_SCHEMA, "agree", "agree/1")
        return None if b is None else b["contradiction"] == "no"


def agree_rules(messages: tuple[Message, ...], text: str) -> bool:
    """The word lists' own rule: two parts of the reply, read alone, decide the same point differently."""
    kept = [s for s in sentences(text) if not INSTRUCTION.search(s)]
    said: dict[str, set] = {}
    for part in (p for s in kept for p in rules.parts(s)):
        r: ReplyFacts = rules.read_reply(messages, part)
        if r.site in ("affected", "spared"):
            said.setdefault("site", set()).add(r.site)
        for k in ("power", "start", "stop"):
            x = getattr(r, k)
            if x.how == "value":
                said.setdefault(k, set()).add((x.value, x.day))
        for ref in r.targets if r.earlier in ("ends", "changes") else ():
            said.setdefault(ref, set()).add("ends")
        if r.earlier == "stays":
            said.setdefault("all", set()).add("stays")
    if "all" in said and any(k.startswith("m") for k in said):
        return False
    return all(len(v) < 2 for v in said.values())
