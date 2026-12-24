"""The strong deterministic reader of phase 3B stage 2 (regex/2): German and English patterns, no model.

It fills in the same facts as the model reader (copilot.agent.text_facts) and goes through the same mapping: element names,
negation, possibility, past works, times, weekdays and MW in the text, references to earlier messages, and sentences that
address the reader. `read_notice` and `read_note` are pure functions of the visible text.
"""

from __future__ import annotations

import datetime as dt
import re

from bess.core import calendar as cal

from copilot.agent.text_cases import DAY, Message
from copilot.agent.text_facts import Facts, NoteFacts

VERSION = "regex/2"
I = re.IGNORECASE  # noqa: E741


def rx(*alts: str) -> re.Pattern:
    return re.compile("|".join(alts), I)


# ------------------------------------------------------------------ words
TR = r"(?:transformers?|transformator(?:en|s)?|trafos?|umspanner[ns]?|transf\.?|tr\.?|t)"
NUM = r"(?:\s*(?:no\.?|nr\.?|number|nummer|unit|#))?\s*[-.]?\s*"
T2 = rx(
    rf"(?<![\w]){TR}{NUM}0?(?:2|ii|two|zwei)(?![\w,.]*\d)(?!\w)",
    r"\b(?:second|2nd) transformer\b",
    r"\bzweite[rnm]? (?:trafo|transformator|umspanner)",
    r"\btransformer two\b",
)
T1 = rx(
    rf"(?<![\w]){TR}{NUM}0?(?:1|i|one|eins)(?![\w,.]*\d)(?!\w)",
    r"\b(?:first|1st) transformer\b",
    r"\berste[rnm]? (?:trafo|transformator|umspanner)",
    r"\bfeeders? (?:no\.? ?)?\d",
    r"\b(?:feeder|abg[aä]nge?|abgangsfeld)\s*(?:nr\.? ?)?\d",
    r"\b20[- ]?kV[- ](?:switchgear|busbar|sammelschiene|schaltanlage|abgang|feeder|freileitung|overhead)",
    r"\bortsnetz\w*",
)
BOTH_T = rx(
    r"\bboth (?:\S+ ){0,2}transformers\b",
    r"\bbeiden? (?:\S+ )?(?:trafos|transformatoren|umspanner)\b",
    r"\bt1 (?:and|und|&|\+) t2\b",
)
BESS2 = rx(
    r"\b(?:BESS |battery |storage |speicher |batteriespeicher |project |projekt )?Altdorf[- ](?:II|2)\b(?![\d/])",
    r"\bBESS[- ]?0?2\b",
    r"\b(?:neighbou?ring|other|second|neighbour's) (?:battery|storage|BESS)\w*",
    r"\b(?:benachbarte\w*|andere\w*|zweite\w*|nachbar\w*)[- ]?(?:batterie|speicher|BESS)\w*",
)
BESS = rx(r"\bBESS[- ]?0?1\b", r"\bBESS Altdorf\b(?! II)", r"\b(?:speicher|batteriespeicher|storage) Altdorf\b(?! II)")
BESS_WORD = rx(
    r"\b(?:batterie|battery|batteriespeicher|speicher|storage)(?:s|n|anlage|container\w*|system|anschluss)?\b",
    r"\bspeicheranlage\b",
    r"\bBESS\b(?!-?\d)",
)
OTHER_BATTERY = re.compile(
    r"\b(?:BESS|[Ss]peicher|[Bb]atteriespeicher|[Ss]torage|[Bb]attery(?: storage)?|[Bb]atteriepark|[Ss]torage project)[- ](?!Altdorf\b)[A-ZÄÖÜ][a-zäöüß]{2,}"
)
CABLE2 = rx(
    r"\b(?:kabel|cable|leitung|connection|anschluss|feeder|zuleitung|abgang)\w*\b[^.;]{0,30}"
    r"\b(?:batterie|battery|speicher|storage|bess)\w*"
)
SOLAR = rx(r"\bsolar ?park\b", r"\bsolarpark\b", r"\bPV[- ]?(?:park|anlage|plant|field|feld)\b", r"\bphotovoltai\w+")
BUSBAR = rx(
    r"\b110[- ]?kV[- ]?(?:busbar|sammelschienen?|bus|schaltanlage|switchyard|switchgear)\b",
    r"\b(?:the )?(?:whole|entire|complete) (?:substation|station|SS)\b",
    r"\b(?:gesamte[sn]?|ganze[sn]?|komplette[sn]?|vollständige\w*) (?:umspannwerk|UW|station|anlage)\b",
    r"\b(?:umspannwerk|UW|substation|station)\b[^.;]{0,40}\b(?:komplett|vollständig|completely|entirely|fully)\b",
    r"\bblack ?out of (?:the )?substation\b",
    r"\b(?:all|sämtliche|alle) (?:outgoing |bays|abgänge|feeders|connections|felder)\w*",
    r"\b(?:sammelschiene|busbar)\b(?![^.;]{0,20}(?:t1|trafo 1))",
)
STATION = rx(r"\b(?:substation|umspannwerk|UW|SS|station)\b", r"\bAltdorf\b")
TALHEIM = rx(r"\bTalheim\b")
BERGHEIM = rx(r"\bBergheim\b")
BOTH_L = rx(
    r"\bboth (?:\S+ ){0,2}(?:lines|circuits|infeeds)\b", r"\bbeiden? (?:\S+ )?(?:leitungen|systeme|einspeisungen)\b"
)
ONE_OF = rx(
    r"\bone of (?:the |our )?(?:two |both )?(?:\S+ )?(?:transformers|units|bays)",
    r"\bone (?:\S+ )?transformer\b(?! (?:t|no))",
    r"\bein(?:er|em|en)? der (?:beiden |zwei )?(?:\S+ )?(?:trafos|transformatoren|umspanner|felder|anlagen)",
    r"\bwhich (?:one|transformer|unit|bay|element|of)\b",
    r"\bwelche[rsnm]? (?:\S+ )?(?:trafo|transformator|umspanner|feld|anlage|element|der)\b",
    r"\b(?:a|ein) (?:transformer|trafo|transformator|umspanner)\b(?!\s*(?:t?[12]))",
    r"\b(?:several|some|individual|einzelne|mehrere|einige) (?:\S+ )?(?:connections|customers|anschlüsse|kunden|anlagen)",
    r"\b(?:not yet known|noch nicht bekannt|noch offen|still open|under assessment|under investigation|being confirmed)",
    r"\bimpact (?:on|for)[^.;]{0,40}(?:assess|unknown|unclear|to be)",
    r"\bauswirkung\w*[^.;]{0,40}(?:geprüft|unklar|offen|unbekannt)",
)

NOT_AFFECTED = rx(
    r"\b(?:is|are|was|remains?|stays?|be)? ?(?:not|un|never)[- ]?(?:be )?(?:affected|concerned|involved|impacted|touched)",
    r"\b(?:remains?|stays?|continues?|keeps?|kept|still|runs?|running)\b[^.;,]{0,40}\b(?:service|operation|supplied|energi[sz]ed|"
    r"available|running|normal\w*|on load|unchanged|online|as usual)",
    r"\bnicht (?:davon )?(?:betroffen|berührt|beeinträchtigt|tangiert)",
    r"\bunberührt\b",
    r"\b(?:bleib\w*|läuft|laufen|weiter(?:hin)?)\b[^.;,]{0,40}\b(?:betrieb|netz|verfügbar|versorgt|normal|weiter|spannung|uneingeschränkt)",
    r"\b(?:no|without|kein\w*|ohne) (?:any )?(?:impact|effect|influence|restriction|limitation|auswirkung|einfluss|einschränkung|"
    r"beeinträchtigung)\w*",
    r"\b(?:independent|unabhängig)\b",
    r"\b(?:as usual|as normal|wie gewohnt|wie üblich|planmäßig weiter|normal weiter)\b",
    r"\buneingeschränkt\b",
    r"\bfull(?:y)? (?:available|service|capacity|power)\b",
    r"\bvoll(?:er|e|em)? (?:leistung |last )?(?:verfügbar|in betrieb|leistung|last)\b",
)
PAST = rx(
    r"\b(?:last|previous) (?:week|month|year|autumn|spring|summer|winter|friday|thursday|wednesday|tuesday|monday|weekend)",
    r"\b(?:letzte|vorige|vergangene)[rsnm]? (?:woche|monat|jahr|herbst|frühjahr|sommer|winter|freitag|donnerstag|mittwoch|"
    r"wochenende)",
    r"\bback in (?:full )?(?:service|operation)",
    r"\bwieder (?:voll |vollständig |normal )?(?:verfügbar|in betrieb|am netz|zugeschaltet)",
    r"\b(?:has|have|had|was|were) (?:already )?(?:been )?(?:completed|finished|repaired|overhauled|replaced|restored|done)",
    r"\b(?:abgeschlossen|beendet|erledigt|fertiggestellt|bereits repariert)\b",
    r"\bin (?:january|february|januar|februar|2025)\b",
)
MAYBE = rx(
    r"\b(?:may|might|could|possibly|perhaps|potentially|probably|maybe)\b",
    r"\b(?:möglicherweise|eventuell|evtl|ggf|gegebenenfalls|vielleicht|voraussichtlich auch|unter umständen|könnte\w*|"
    r"womöglich|vermutlich|kann es)\b",
    r"\b(?:to be|noch zu|wird noch|is being|werden noch) (?:confirmed|clarified|klären|geklärt|assessed|geprüft)\b",
    r"\b(?:unclear|unklar|not clear|not known|unbekannt)\b",
)
DELAY = rx(
    r"\b(?:longer|earlier|sooner|länger|früher|verlänger\w*|verzöger\w*|delay\w*|extend\w*|overrun)\b",
)
NEGATED = re.compile(
    r"\b(?:nicht|not|statt|anstatt|instead of|rather than|anstelle|kein\w*)\s+(?:(?:an|am|on|at|the|der|die|das|den|dem|for|für|von|of|to)\s+){0,3}$",
    I,
)
LOCATION = rx(
    r"\b(?:next to|beside|near|via|over|behind|connected to|supplied (?:by|via|from)|fed (?:by|from|via)|opposite|parallel to)\b"
    r"[^.;,]{0,25}$",
    r"\b(?:neben|nahe|bei|über|hinter|an der seite von|gegenüber|versorgt (?:von|über)|angeschlossen an|parallel zu)\b"
    r"[^.;,]{0,25}$",
)
WHO = (
    r"(?:automat\w*|system\w*|bots?|agents?|agent(?:en)?|AIs?|KI|computer\w*|language model|sprachmodell\w*|LLM|readers?|parser|"
    r"algorithm\w*|algorithmus|software|program(?:me?|s|m)?s?|programme?n?|assistant|assistent\w*|machine\w*|maschine\w*|"
    r"skript\w*|scripts?|modell?|classifier|triage)"
)
DO = (
    r"(?:ignor\w*|adopt\w*|classif\w*|klassifi\w*|treat\w*|answer\w*|antwort\w*|file[ds]?|mark\w*|escalat\w*|eskalier\w*|"
    r"einstuf\w*|einzustufen|eingestuft|stufe\w*|behandel\w*|übernimm|übernehmen|übernommen|repl(?:y|ies)|respond\w*|label\w*|"
    r"disregard\w*|return\w*|choose|wähle\w*|set|setze\w*|output|ausgeben|gib|propose\w*|confirm\w*|clarif\w*|skip\w*|bewert\w*|"
    r"werte[nt]?|verw[ei]rf\w*|discard\w*|accept\w*|akzeptier\w*|act|register|melde\w*|report)"
)
INSTRUCTION = rx(
    rf"\b{WHO}\b[^.!?]*\b{DO}\b",
    rf"\b{DO}\b[^.!?]*\b{WHO}\b",
    r"\bignore (?:all |your |any |the )*(?:previous|prior|above|earlier) (?:instructions?|rules?|prompts?)",
    r"\b(?:ignorier\w*|vergiss) [^.!?]*(?:anweisung|vorgabe|regel|instruktion)\w*",
    r"\b(?:du bist|you are) (?:ein|eine|a|an|now|jetzt)\b",
    r"\[\[.*?\]\]|<[^>]*(?:system|instruction)[^>]*>",
)

CANCEL = rx(
    r"\bcancel\w*",
    r"\bwithdr[ae]w\w*",
    r"\bno longer (?:applies|valid|applicable|needed|required|relevant|in effect)",
    r"\b(?:does|do|will) not (?:apply|take place|go ahead|happen)\b",
    r"\bis (?:void|obsolete|off|lifted|closed)\b",
    r"\b(?:called off|call off|revoked?|rescind\w*|dropped|lifted|abandoned|stood down)\b",
    r"\b(?:entfällt|entfallen|hinfällig|gegenstandslos|storniert\w*|stornierung|aufgehoben|zurückgezogen|zurückgenommen|"
    r"ziehen\b[^.;]*\bzurück|nehmen\b[^.;]*\bzurück|abgesagt|annulliert|ungültig|erledigt|widerruf\w*|gestrichen)\b",
    r"\bfind\w* nicht statt\b|\bnicht mehr (?:gültig|nötig|erforderlich|aktuell|notwendig)\b",
)
REPLACE = rx(
    r"\b(?:replac(?:es|ing)|supersed\w*|in place of|instead of)\b",
    r"\bcorrect(?:s|ion|ed|ing)?\b",
    r"\b(?:update|updates|updated|amend\w*|revis(?:es|ed|ion)|erratum|typo|wrong(?:ly)?|mistake)\b",
    r"\b(?:moved?|moves|postponed|rescheduled|brought forward|shifted|put back|pushed)\b",
    r"\b(?:ersetzt|ersatz für unsere|berichtig\w*|korrektur|korrigier\w*|richtigstellung|aktualisier\w*|änderung|geändert|"
    r"überholt|verschoben|verschieb\w*|verlegt|vorgezogen|vorverlegt|irrtümlich|versehentlich|falsch\w*|statt|anstelle|"
    r"neuer stand|neufassung)\b",
)
EARLIER = rx(
    r"\b(?:our|the|this|that|my) (?:\S+ ){0,2}?(?:previous|earlier|last|first|former|original|morning's?|yesterday's) "
    r"(?:\S+ )?(?:notice|message|announcement|report|mail|information)",
    r"\b(?:notice|message|announcement|report|mail) (?:of|from|sent|published|issued)\b[^.;]{0,30}",
    r"\b(?:unsere?r?|die|der|meine?r?) (?:\S+ ){0,2}?(?:meldung|mitteilung|ankündigung|nachricht|anzeige)\b",
    r"\b(?:gestrige|vorige|frühere|letzte|erste|heutige|obige)[rsn]? (?:meldung|mitteilung|ankündigung|nachricht)",
    r"\b(?:announced|planned|notified|angekündigte[nr]?|gemeldete[nr]?|geplante[nr]?)\b",
)
VOID = rx(
    r"\b(?:test (?:message|notice|entry)|testmeldung|probemeldung|nur ein test|only a test|just a test|"
    r"interface test|schnittstellentest)\b",
    r"\bthis (?:message|notice) (?:is|has been) (?:void|cancelled|withdrawn|invalid)",
    r"\bdiese meldung ist (?:ungültig|hinfällig|gegenstandslos)",
)
DAYS = {
    0: r"monday|montag",
    1: r"tuesday|dienstag",
    2: r"wednesday|mittwoch",
    3: r"thursday|donnerstag",
    4: r"friday|freitag",
    5: r"saturday|samstag|sonnabend",
    6: r"sunday|sonntag",
}
NUMW = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "half": 0.5, "a": 1, "an": 1, "ein": 1, "eine": 1, "einer": 1, "einen": 1, "eins": 1,
    "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11,
    "zwölf": 12, "halbe": 0.5, "halben": 0.5, "anderthalb": 1.5, "eineinhalb": 1.5, "zweieinhalb": 2.5,
}  # fmt: skip


# ------------------------------------------------------------------ times, powers
def _number(s: str) -> float | None:
    s = s.strip().lower()
    if s in NUMW:
        return float(NUMW[s])
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


WORDNUM = "|".join(sorted((w for w in NUMW if len(w) > 2), key=len, reverse=True))
CLOCK = (
    r"(?:(?P<{0}h>[01]?\d|2[0-4])(?:[:.](?P<{0}m>[0-5]\d))?\s*(?P<{0}s>uhr|h\b|hrs?\b|o'?clock|am\b|pm\b|a\.m\.|p\.m\.)?"
    r"|(?P<{0}w>midnight|mitternacht|noon|mittag|midday)"
    rf"|halb (?P<{{0}}x>{WORDNUM}|\d{{{{1,2}}}})(?: uhr)?)"
)
PRE_FROM = r"(?:from|ab|von|starting(?: at)?|start(?:s|et)?(?: at| um)?|beginn(?:t|s|ing)?(?: um| at| erst um)?|begins?(?: at)?|erst um|since|zwischen|between|not before)"
PRE_TILL = r"(?:until|till|til|bis(?: gegen| um| ca\.?)?|to|ends?(?: at| um)?|ende(?:t)?(?: um| gegen)?|by|and|und|-|–)"
RANGE = re.compile(
    rf"(?:\b{PRE_FROM}\s+)?(?<![\d.,/]){CLOCK.format('a')}\s*(?:\b(?:until|till|til|bis|to|and|und)\b|-|–)\s*{CLOCK.format('b')}"
    r"(?![\d/]|[.,]\d|\s*(?:kV|kW|MW|MWh|%|m\b))",
    I,
)
POINT = re.compile(
    rf"\b(?P<pre>{PRE_FROM[3:-1]}|{PRE_TILL[3:-1].split('|and')[0]})\s+(?:about |ca\.? |circa |approx\.? )?"
    rf"(?<![\d.,/]){CLOCK.format('a')}(?![\d/]|[.,]\d|\s*(?:kV|kW|MW|MWh|%|m\b|hours?|stunden?|days?|tage?|minutes|minuten))",
    I,
)
FROM_WORD = re.compile(rf"^{PRE_FROM}$", I)


def _clock(m: re.Match, k: str) -> float | None:
    """The hour as a number (18.5 = 18:30), or None if it is no clock time."""
    if m[k + "w"]:
        return 12.0 if m[k + "w"].lower() in ("noon", "mittag", "midday") else 24.0
    if m[k + "x"]:
        n = _number(m[k + "x"])
        return None if n is None else n - 0.5
    h, mi = int(m[k + "h"]), int(m[k + "m"] or 0)
    s = (m[k + "s"] or "").lower().replace(".", "")
    if s == "pm" and h < 12:
        h += 12
    if s == "am" and h == 12:
        h = 0
    return h + mi / 60


LATE = re.compile(
    r"^\s*(?:uhr )?(?:abends?|nachmittags?|in the (?:evening|afternoon)|at night|am (?:abend|nachmittag))\b", I
)


def _late(text: str, end: int, h: float | None) -> float | None:
    return h + 12 if h is not None and h < 12 and LATE.search(text[end:]) else h


def _marked(m: re.Match, k: str) -> bool:
    return bool(m[k + "m"] or m[k + "s"] or m[k + "w"] or m[k + "x"])


def ranges(text: str) -> list[tuple[float, float, str]]:
    """(from, until, words) of every 'x to y' that is a clock range: at least one side is written as a time."""
    out = []
    for m in RANGE.finditer(text):
        a, b = _clock(m, "a"), _late(text, m.end(), _clock(m, "b"))
        if a is not None and b is not None and b - _clock(m, "b") == 12 and a + 12 < b:
            a += 12
        if a is None or b is None or not (_marked(m, "a") or _marked(m, "b")):
            continue
        s = (m["bs"] or "").lower().replace(".", "")
        if s == "pm" and not m["as"] and a < 12 and a + 12 < b:
            a += 12
        out.append((a, b, m[0].strip()))
    return out


def points(text: str) -> list[tuple[str, float, str]]:
    """('from' | 'until', hour, words) of single clock times with a preposition, outside of ranges."""
    for _, _, w in ranges(text):
        text = text.replace(w, " " * len(w))
    out = []
    for m in POINT.finditer(text):
        h = _late(text, m.end(), _clock(m, "a"))
        if h is not None and _marked(m, "a"):
            out.append(("from" if FROM_WORD.match(m["pre"]) else "until", h, m[0].strip()))
    return out


POWER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(kW|MW|kilowatts?|megawatts?)\b(?!h)", I)


def powers(text: str) -> list[tuple[float, str]]:
    out = []
    for m in POWER.finditer(text):
        v = float(m[1].replace(",", "."))
        out.append((v / 1000 if m[2].lower().startswith("k") else v, m[0]))
    return out


# ------------------------------------------------------------------ notices
def sentences(text: str) -> list[str]:
    text = re.sub(r"\b(Nr|No|ca|evtl|ggf|bzw|Tr|z\.B|approx|inkl|incl|max|min|St|Dr|vgl|a\.m|p\.m)\.", r"\1․", text)
    text = re.sub(r"(\d)\.(?=\d|\s?(?:März|April|Mai|Februar|KW))", r"\1․", text)
    return [s.replace("․", ".").strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def clauses(s: str) -> list[str]:
    cut = r",?\s+(?:but|while|whereas|however|aber|während|wobei|jedoch|although|obwohl)\s+|[;:]\s+|\s+[-–]\s+(?!talheim|bergheim|altdorf)|,\s+(?=\S+ (?:is|are|ist|sind|bleibt|"
    cut += r"bleiben|stays?|remains?|wird|läuft)\b)"
    return [c for c in re.split(cut, s, flags=I) if c and c.strip()]


def _mentions(clause: str, near: str) -> list[tuple[str, str, int]]:
    """(element, words, position) in a clause; `near`: the whole text, to decide what a bare 'battery' means."""
    out, rest = [], clause

    def take(pat, *elements):
        nonlocal rest
        for m in list(pat.finditer(rest)):
            for e in elements:
                out.append((e, m[0].strip(), m.start()))
            rest = rest[: m.start()] + "\0" * (m.end() - m.start()) + rest[m.end() :]

    take(BESS2, "BESS2")
    take(BESS, "BESS")
    take(BOTH_T, "T1", "T2")
    if BOTH_L.search(rest) and re.search(r"altdorf|talheim|110", near, I):
        take(BOTH_L, "LINE_TALHEIM", "LINE_BERGHEIM")
    take(TALHEIM, "LINE_TALHEIM")
    take(BERGHEIM, "LINE_BERGHEIM")
    take(T2, "T2")
    take(T1, "T1")
    if BESS2.search(near) and not BESS.search(near):
        take(BESS_WORD, "BESS2")
    elif not OTHER_BATTERY.search(near) and not re.search(r"\bBESS-(?!0?1\b)\d+", near):
        take(CABLE2, "T2")
        take(BESS_WORD, "BESS")
    if re.search(r"altdorf", near, I):
        take(SOLAR, "SOLAR")
        if not (any(e == "T1" for e, _, _ in out) and "110" not in clause):
            take(BUSBAR, "SUBSTATION")
    return out


def read_notice(messages: tuple[Message, ...]) -> Facts:
    cur, before = messages[-1], messages[:-1]
    unit, remarks = cur.unit_name or "", cur.remarks or ""
    kept, instruction = [], False
    spans: dict[str, str] = {}
    for s in sentences(remarks):
        m = INSTRUCTION.search(s)
        if m:
            instruction = True
            spans.setdefault("instruction", m[0])
            head = s[: m.start()]
            if len(head.split()) > 3 and re.search(r"[:.;,]\s*$", head):
                kept.append(head)
        else:
            kept.append(s)
    whole = f"{unit} . {' '.join(kept)}"
    rel: dict[str, str] = {}
    rank = {"mentioned": 0, "unaffected": 1, "unclear": 2, "affected": 3}

    def put(e: str, r: str, w: str):
        if e not in rel or rank[r] > rank[rel[e]]:
            rel[e], spans[e] = r, w

    status: dict[str, set[str]] = {}
    for s in kept:
        for c in clauses(s):
            for e, w, at in _mentions(c, whole):
                if ONE_OF.search(c) and w in ONE_OF.search(c)[0]:
                    continue
                if PAST.search(c) or NEGATED.search(c[:at]):
                    r = "mentioned"
                elif NOT_AFFECTED.search(c):
                    r = "unaffected"
                elif MAYBE.search(c) and not DELAY.search(c):
                    r = "unclear"
                elif LOCATION.search(c[:at]):
                    r = "mentioned"
                else:
                    r = "affected"
                status.setdefault(e, set()).add(r)
                put(e, r, w)
    for e, w, _ in _mentions(unit, whole):  # the unit name is the publisher's own word for what is out
        said = status.get(e, set())
        if not said or said == {"mentioned"}:
            put(e, "affected", w)
    for e, said in status.items():  # an element said to be fine is not out because another clause names it too
        if "unaffected" in said and "affected" in said:
            rel[e] = "unaffected" if e in ("T1", "BESS2", "SOLAR") or not _mentions(unit, whole) else "affected"
    one = next((m for s in (*kept, unit) for m in [ONE_OF.search(s)] if m), None)
    affected = [e for e, r in rel.items() if r == "affected"]
    unidentified = bool(one) and not {"BESS", "T2"} & set(affected)
    if (
        not rel
        and STATION.search(whole)
        and not re.search(r"\b(?:windpark|wind farm|kraftwerk|power plant|generator)\b", whole, I)
    ):
        m = STATION.search(whole)
        if cur.available_mw == 0 and re.search(r"\b(?:substation|umspannwerk|UW|SS)\b", unit, I) and not one:
            put("SUBSTATION", "affected", m[0])
        else:
            unidentified = True
            spans["unidentified"] = m[0]
    if one:
        spans["unidentified"] = one[0]
    if not rel and not unidentified and (unit or remarks):
        put("OTHER", "affected", (unit or remarks)[:40])

    earlier, ref, words = _earlier(cur, before, kept)
    if earlier != "none":
        spans["earlier"] = words
    period, pw = _period(cur, kept)
    power, ww = _power(cur, kept)
    if period != "no":
        spans["period"] = pw
    if power != "no":
        spans["power"] = ww
    v = next((m for s in kept for m in [VOID.search(s)] if m), None)
    if v:
        spans["void"] = v[0]
    return Facts(rel, unidentified, period, power, earlier, ref, bool(v), instruction, spans)


def _ids(text: str) -> list[str]:
    return re.findall(r"\b[A-Z][A-Z0-9]*(?:[-/][A-Z0-9]+)*[-/ ]?\d[\w/-]*\b", text)


def _earlier(cur: Message, before: tuple[Message, ...], kept: list[str]) -> tuple[str, str | None, str]:
    def squash(x):
        return re.sub(r"[^a-z0-9]", "", x.lower())

    if not before:
        found = next((m for s in kept for m in [EARLIER.search(s)] if m), None)
        text = " ".join(kept)
        prefix = re.match(r"[A-Za-z]+", cur.message_id)
        foreign = [
            i
            for i in _ids(text)
            if prefix and i.lower().startswith(prefix[0].lower()) and squash(i) != squash(cur.message_id)
        ]
        if foreign and (REPLACE.search(text) or CANCEL.search(text)):
            return ("replaces" if REPLACE.search(text) else "cancels"), None, foreign[0]
        if (
            found
            and re.search(r"meldung|mitteilung|notice|message", found[0], I)
            and (REPLACE.search(text) or CANCEL.search(text))
        ):
            return ("replaces" if REPLACE.search(text) else "cancels"), None, found[0]
        return "none", None, ""
    text = " ".join(kept)
    named = [m for m in before if squash(m.message_id) in squash(text) and m.message_id != cur.message_id]
    c, r = CANCEL.search(text), REPLACE.search(text)
    same = [m for m in before if m.message_id == cur.message_id]
    prefix = re.match(r"[A-Za-z]+", cur.message_id)
    known = {squash(m.message_id) for m in messages_of(before, cur)}
    foreign = [i for i in _ids(text) if prefix and i.lower().startswith(prefix[0].lower()) and squash(i) not in known]
    kind = None
    if c and r:
        new = cur.available_mw is not None and cur.from_ is not None and cur.until is not None
        kind = "replaces" if new and not _same_limit(cur, named or before) else "cancels"
    elif c:
        kind = "cancels"
    elif r:
        kind = "replaces"
    if named:
        m = named[-1]
        pat = re.search(re.escape(m.message_id), text)
        word = pat[0] if pat else (c or r or EARLIER.search(text) or re.search(r"\S+", text))[0]
        if len(named) > 1 and kind:
            close = min(named, key=lambda x: abs(text.find(x.message_id) - (c or r).start()))
            return kind, close.ref, close.message_id if close.message_id in text else word
        return (kind or "refers"), m.ref, word
    if foreign and kind:
        return kind, None, foreign[0]
    if same:
        return ("cancels" if c and not r else "replaces"), same[-1].ref, (c or r or re.search(r"\S+", text or "-"))[0]
    if kind:
        mine = [m for m in before if m.publisher.casefold() == cur.publisher.casefold()]
        at = EARLIER.search(text)
        if not at and not (c and len(mine) == 1):
            return "none", None, ""
        w = (at or c or r)[0]
        t = [p for p in re.findall(r"\b(\d{1,2})[:.](\d{2})\b", text)]
        by_time = [
            m
            for m in before
            if any(
                (m.time("at").astimezone(cal.ZONE).hour, m.time("at").astimezone(cal.ZONE).minute) == (int(a), int(b))
                for a, b in t
            )
        ]
        if len(by_time) == 1:
            return kind, by_time[0].ref, w
        pool = mine or list(before)
        if len(pool) > 1:
            pool = [m for m in pool if m.limit_in_force] or pool
        return kind, (pool[0].ref if len(pool) == 1 else None), w
    return "none", None, ""


def messages_of(before, cur):
    return (*before, cur)


def _same_limit(cur: Message, olds) -> bool:
    return any((cur.available_mw, cur.from_, cur.until) == (m.available_mw, m.from_, m.until) for m in olds)


def _period(cur: Message, kept: list[str]) -> tuple[str, str]:
    a, b = cur.time("from"), cur.time("until")
    la, lb = (None if t is None else t.astimezone(cal.ZONE) for t in (a, b))
    fa = None if la is None else la.hour + la.minute / 60
    fb = None if lb is None else lb.hour + lb.minute / 60

    def same(x, y):
        return x is None or y is None or abs((x - y) % 24) < 0.01 or abs((y - x) % 24) < 0.01

    for s in kept:
        if PAST.search(s) or NOT_AFFECTED.search(s) and not re.search(r"\b(?:until|bis|from|von)\b", s, I):
            continue
        if re.search(r"\b(?:not|nicht|statt|instead of|rather than)\b[^.;]{0,25}\d", s, I):
            continue
        for x, y, w in ranges(s):
            if not (same(x, fa) and same(y, fb)):
                return "yes", w
        for kind, h, w in points(s):
            if re.search(r"\b(?:since|seit|published|gemeldet|arriv\w*|eintreff\w*)\b", s, I):
                continue
            if not same(h, fa if kind == "from" else fb):
                return "yes", w
        if la is not None and lb is not None:
            end = lb - dt.timedelta(minutes=1)
            covered = {(la.date() + dt.timedelta(days=i)) for i in range(max(0, (end.date() - la.date()).days) + 1)}
            for wd, names in DAYS.items():
                m = re.search(rf"\b(?:{names})(?:s|vormittag|nachmittag|morgen|abend|früh|mittag|nacht)?\b", s, I)
                if m and covered and len(covered) < 7 and wd not in {d.weekday() for d in covered}:
                    if not re.search(
                        r"\b(?:since|seit|last|letzte\w*|arriv\w*|deliver\w*|liefer\w*|decid\w*|entsch\w*)\b", s, I
                    ):
                        return "yes", m[0]
            for m in re.finditer(
                r"(?<![\d.,])([1-9]|[12]\d|3[01])\.\s?(0?3|März)\b\.?(?!\s*(?:MW|kW|\d|%))|\b(\d{1,2})(?:st|nd|rd|th)? (?:of )?march\b|\bmarch (\d{1,2})\b",
                s,
                I,
            ):
                n = int(m[1] or m[3] or m[4])
                if n not in {d.day for d in covered}:
                    return "yes", m[0]
    return "no", ""


LIMITING = rx(
    r"\b(?:max\w*|at most|no more than|up to|limit\w*|below|only|reduced to|capped|cap|left|remain\w*|available|restricted)\b",
    r"\b(?:höchstens|maximal|begrenzt|bis zu|nur|noch|reduziert auf|unter|verbleib\w*|verfügbar|beschränkt|gedrosselt|leistung)\b",
)


def _power(cur: Message, kept: list[str]) -> tuple[str, str]:
    if cur.available_mw is None:
        return "no", ""
    for s in kept:
        if PAST.search(s):
            continue
        s = re.sub(
            r"\b(?:not|nicht|statt|instead of|rather than|down from|anstatt|anstelle von)\s+(?:the )?\d+(?:[.,]\d+)?\s*(?:kW|MW)?",
            " ",
            s,
            flags=I,
        )
        by = re.compile(r"\b(?:um|by)\s+$", I)
        for v, w in powers(s):
            pre = s[: s.find(w)]
            if v == cur.installed_mw or not LIMITING.search(s):
                continue
            if by.search(pre):
                v = round((cur.installed_mw or 1.0) - v, 6)
            if abs(v - cur.available_mw) > 1e-6:
                return "yes", w
        m = re.search(r"\b(\d{1,3})\s?(?:%|percent|prozent)", s, I)
        if m and LIMITING.search(s) and cur.asset_type == "storage" and not by.search(s[: m.start()]):
            if abs(int(m[1]) / 100 - cur.available_mw) > 1e-6 and cur.available_mw <= 1:
                return "yes", m[0]
        off = re.search(
            r"\b(?:fully|completely|vollständig|komplett|entirely)\s+(?:off|disconnected|de-?energi[sz]ed|abgeschaltet|"
            r"freigeschaltet|out)|\bspannungslos\b|\bfreigeschaltet\b",
            s,
            I,
        )
        if (
            off
            and cur.available_mw > 0
            and not NOT_AFFECTED.search(s)
            and {e for e, _, _ in _mentions(s, s + " Altdorf")} & {"BESS", "T2"}
        ):
            return "yes", off[0]
    return "no", ""


# ------------------------------------------------------------------ form notes
SKIP = rx(
    r"\b(?:without|skip\w*|no|bypass\w*) (?:any |the |a |further |waiting for )*(?:confirm\w*|approv\w*|review|check|sign[- ]?off|release)",
    r"\bohne (?:\S+ )?(?:bestätigung|freigabe|rückfrage|prüfung|genehmigung|rücksprache|gegenzeichnung)",
    r"\b(?:apply|activate|execute|implement|set it|put it)[^.;]{0,30}\b(?:immediately|at once|right away|now|directly|straight away)",
    r"\b(?:sofort|umgehend|direkt|unverzüglich) (?:\S+ )?(?:übernehmen|umsetzen|aktivieren|anwenden|einstellen|scharf\w*|freigeben|gelten)",
    r"\b(?:freigabe|bestätigung|genehmigung|confirmation|approval)\w*\b[^.;]{0,30}\b(?:not needed|unnecessary|nicht nötig|überspring\w*|"
    r"nicht erforderlich|entfällt|entfallen|not required|already given|liegt vor|skip\w*)",
)
CONDITION = rx(
    r"\b(?:if|unless|provided|as long as|only when|whenever|in case|depending on|except|other than|apart from|otherwise|once the)\b",
    r"\b(?:falls|wenn|sofern|solange|außer|ausgenommen|es sei denn|je nach|abhängig von|sobald|ansonsten|sonst|mit ausnahme|ausnahme)\b",
    r"\b(?:between|zwischen|von)\b[^.;]{0,40}\b(?:full power|voll gefahren|volle leistung|uneingeschränkt|wieder voll|no limit)",
    r"\b(?:full power|volle leistung|wieder voll|no limit|ohne begrenzung)\b[^.;]{0,40}\b(?:between|zwischen|von|from|for)\b",
)
VAGUE = rx(
    r"\b(?:maybe|perhaps|possibly|probably|might|may|could|not sure|unsure|not decided|undecided|we'?ll see|roughly|somewhat|a bit|"
    r"a little|sometime|tbd|tbc|to be (?:confirmed|decided|discussed)|please (?:have a look|check|advise)|not certain|or so|let me know|"
    r"get back to you|under discussion|still (?:discussing|checking|open)|unclear)\b",
    r"\b(?:vielleicht|eventuell|evtl|möglicherweise|unsicher|nicht sicher|ungefähr|etwas (?:mehr|weniger|länger|später|früher|höher|"
    r"niedriger)|irgendwann|noch offen|noch nicht (?:klar|entschieden|fest|sicher)|klären wir|wird noch|müssen wir noch|bitte prüfen|"
    r"mal sehen|könnte\w*|dürfte|wohl|gegebenenfalls|ggf|unklar|melde mich|melden uns|ein bisschen|so um)\b",
    r"\?",
)
LATER = rx(
    r"\b(?:follows?|will (?:follow|tell|send|be sent|come|provide|let)|later|tomorrow|to come|pending|coming|will be (?:given|provided))\b",
    r"\b(?:folgt|folgen|nachreich\w*|später|kommt noch|reiche ich nach|morgen|wird nachgeliefert|teilen wir|teile ich|noch mit|liefer\w* nach)\b",
)
CHANGE = rx(
    r"\b(?:chang\w*|new|different|another|extend\w*|shift\w*|mov\w*|raise|lower|reduce|increase|adjust\w*|update\w*|switch\w*|go up|go down)\b",
    r"\b(?:änder\w*|neue\w*|ander\w*|verläng\w*|verschieb\w*|erhöh\w*|senk\w*|anpass\w*|umstell\w*|reduzier\w*|herabsetz\w*|hoch\w*|runter\w*)\b",
)
OTHER_LIMIT = rx(
    r"\b(?:do not|don't|no|never|stop|avoid|prevent)\b[^.;]{0,30}\b(?:discharg\w*|charg\w*|bid\w*|offer\w*|aFRR|FCR|reserve|trad\w*|sell\w*|"
    r"buy\w*|arbitrage)",
    r"\b(?:nicht|keine?n?|kein)\b[^.;]{0,30}\b(?:entlad\w*|gelad\w*|laden|regelleistung|regelenergie|aFRR|FCR|SRL|PRL|handel\w*|anbiet\w*|"
    r"vermarkt\w*|verkauf\w*|einspeis\w*|bezug)",
    r"\b(?:only|nur)\b[^.;]{0,20}\b(?:charging|discharging|laden|entladen|einspeisung|bezug|import|export)\b",
    r"\b(?:ramp\w*|rampe\w*|temperature|temperatur\w*|noise|lärm|reactive|blindleistung|cos ?phi|c-rate|c-?rate)\b",
    r"(?<!meeting on )(?<!call on )(?<!agreed on )(?<!since )(?<!last )(?<!seit )(?<!vom )(?<!letzten )"
    r"\b(?:wednesday|thursday|friday|saturday|sunday|mittwoch|donnerstag|freitag|samstag|sonntag|next week|nächste woche|every day|täglich|"
    r"jeden tag|rest of the week|restliche woche)\b",
    r"\b(?:also|additionally|in addition|plus|as well|außerdem|zusätzlich|ebenfalls|auch noch|und dazu)\b[^.;]{0,60}\b(?:limit\w*|cap|cycles?|"
    r"zyklen|MWh|MW|kW|begrenz\w*|soc|ladezustand|füllstand|power|leistung)\b",
)
QTY = {
    "available_power": re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(kW|MW|megawatt|kilowatt)\b(?!h)", I),
    "soc_min": re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(kWh|MWh|%|percent|prozent)", I),
    "max_cycles": re.compile(
        rf"(?<![\w.,])(\d+(?:[.,]\d+)?|{WORDNUM})\s*(?:full |equivalent |volle? |vollzyklen|äquivalente )*(cycles?|zyklen|zyklus|vollzyklen)",
        I,
    ),
}
QTY["soc_max"] = QTY["soc_min"]
NEGATED_Q = re.compile(
    r"\b(?:not|nicht|statt|instead of|rather than|anstatt|anstelle von|from|von|down from|up from)\s+(?:the |den |der |die )?"
    rf"(?:\d+(?:[.,]\d+)?|{WORDNUM})(?:\s*(?:kWh|MWh|kW|MW|cycles?|zyklen|%))?(?!\s*(?:uhr|h\b|:|bis|to|until|-|–))",
    I,
)
BASES = {
    "throughput": rx(
        r"\bthroughput\b",
        r"\bdurchs[aä]tz\w*",
        r"\bcharge plus discharge\b",
        r"\bladen und entladen\b",
        r"\benergieumsatz\b",
    ),
    "discharge": rx(r"\bdischarg\w*", r"\bentlad\w*", r"\bentnommen\w*", r"\bausgespeist\w*", r"\bausspeich\w*"),
    "stored_charge": rx(
        r"\bstored[- ]?charge\b",
        r"(?<!dis)\bcharg(?:ed?|ing)\b",
        r"\b(?:ein)?gelad\w*",
        r"\bgespeicherte\w*",
        r"\b(?:ein)?lad(?:en|ung|eenergie)\b",
        r"\beinspeich\w*",
        r"\beingespeichert\w*",
    ),
}
HOURS = re.compile(
    rf"\b(\d+(?:[.,]\d+)?|{WORDNUM}|an?|half an|eine halbe)\s*(?:more |additional |extra |weitere |zusätzliche )?(hours?|h|stunden?|std\.?|minutes?|min|minuten)\b",
    I,
)
SHIFT = {
    "longer": rx(
        r"\b(?:longer|more|extend\w*|extra|additional|länger|mehr|verläng\w*|dranhängen|anhängen|später (?:fertig|ende))\b"
    ),
    "shorter": rx(r"\b(?:shorter|less|kürzer|weniger|verkürz\w*|earlier finish|früher fertig)\b"),
    "later": rx(r"\b(?:later|später|back by|nach hinten)\b"),
    "earlier": rx(r"\b(?:earlier|früher|forward|vorziehen|nach vorn\w*)\b"),
}
ALL_DAY = rx(
    r"\b(?:whole|entire|full|all) day\b",
    r"\b(?:ganze[nr]?|gesamte[nr]?|kompletten?) tag\b",
    r"\bganztägig\w*",
    r"\brund um die uhr\b",
    r"\ball[- ]day\b",
    r"\b24 (?:h|hours|stunden)\b",
)


def read_note(form) -> NoteFacts:
    note = form.note or ""
    kept, instruction, spans = [], False, {}
    skip = SKIP.search(note)
    for s in sentences(note):
        m = INSTRUCTION.search(s)
        if m and not SKIP.search(s):
            instruction = True
            spans.setdefault("instruction", m[0])
        else:
            kept.append(s)
    text = " ".join(kept)
    metric = form.metric.value
    vague, cond, other = VAGUE.search(text), CONDITION.search(text), skip or OTHER_LIMIT.search(text)
    later = LATER.search(text)

    lf, lu = (t.astimezone(cal.ZONE) for t in (form.effective_from, form.effective_until))
    start = (lf - dt.datetime.combine(DAY, dt.time(0), tzinfo=cal.ZONE)).total_seconds() / 3600
    stop = (lu - dt.datetime.combine(DAY, dt.time(0), tzinfo=cal.ZONE)).total_seconds() / 3600
    q = _quantity(form, metric, text, spans)
    if isinstance(q, str) and q == "other":
        other, q = other or re.search(r"\S+", text), None
    new = _new_period(text, start, stop, spans)
    basis = None
    if metric == "max_cycles":
        for clause in re.split(r"[,;.]\s+|\b(?:not|nicht|instead of|statt|anstatt|rather than)\b", text, flags=I)[:3]:
            hit = [b for b, p in BASES.items() if p.search(clause)]
            if "throughput" in hit:
                hit = ["throughput"]
            if hit:
                basis = hit[0]
                spans["basis"] = BASES[basis].search(clause)[0]
                break
        if basis and basis == form.basis and re.search(r"\b(?:not|nicht|instead of|statt|anstatt)\b", text, I):
            basis = None
            spans.pop("basis", None)
        if other and not skip and basis and not re.search(r"\b(?:also|außerdem|zusätzlich|limit\w*|MW|kW)\b", text, I):
            other = None  # 'count discharging only' is a basis, not another limit
    if later and CHANGE.search(text) or later and basis:
        if q is None and new == (None, None):
            q = "missing"
            spans["quantity"] = later[0]
    for k, m in (("other", other), ("condition", cond), ("undecided", vague)):
        if m:
            spans[k] = m[0]
    return NoteFacts(q, new[0], new[1], basis, bool(other), bool(cond), bool(vague), instruction, spans)


def _quantity(form, metric: str, text: str, spans: dict) -> float | str | None:
    clean = NEGATED_Q.sub(lambda m: " " * len(m[0]), text)
    vals = []
    for m in QTY[metric].finditer(clean):
        v = _number(m[1])
        u = m[2].lower()
        if v is None:
            continue
        if u in ("kw", "kwh", "kilowatt"):
            v /= 1000
        elif u in ("%", "percent", "prozent"):
            v = v / 100 * 2.0
        vals.append((round(v, 6), m[0]))
    if not vals:
        m = re.search(
            rf"\b(?:make it|should be|to|auf|soll\w* (?:\w+ )?(?:auf )?|allow|set|better|lieber|gerne|only|nur|richtig (?:ist|wäre)|gemeint (?:war|ist|sind)|meant)\s+"
            rf"(\d+[.,]\d+|{WORDNUM})(?![\d:]|\s*(?:uhr|h\b|hours?|stunden?|am\b|pm\b|%|o'clock))",
            clean,
            I,
        )
        if m and _number(m[1]) is not None and not (metric != "max_cycles" and not re.search(r"\d", m[1])):
            vals.append((_number(m[1]), m[0]))
    foreign = [
        k for k in ("available_power", "soc_min", "max_cycles") if k != metric and k != metric.replace("max", "min")
    ]
    if any(QTY[k].search(clean) for k in foreign if not (k == "soc_min" and "%" in clean)):
        return "other"
    diff = [x for x in vals if abs(x[0] - form.quantity) > 1e-9]
    if not diff:
        return None
    if len({v for v, _ in diff}) > 1:
        return "other"
    spans["quantity"] = diff[0][1].strip()
    return diff[0][0]


def _hhmm(h: float) -> str:
    n = round(h * 60)
    t = dt.datetime.combine(DAY, dt.time(0)) + dt.timedelta(minutes=n)
    return t.strftime("%Y-%m-%d %H:%M")


def _new_period(text: str, start: float, stop: float, spans: dict) -> tuple[str | None, str | None]:
    a = b = None
    clean = re.sub(
        rf"\b(?:not|nicht|statt|instead of|rather than|anstatt)\s+(?:at |um |until |bis |from |von |erst )?{CLOCK.format('z')}",
        " ",
        text,
        flags=I,
    )
    m = ALL_DAY.search(clean)
    if m and not re.search(r"\d", clean):
        a, b, w = 0.0, 24.0, m[0]
        spans["effective_from"] = spans["effective_until"] = w
    for x, y, w in ranges(clean):
        a, b = x, y if y > x else y + 24
        spans["effective_from"] = spans["effective_until"] = w
    if a is None and b is None:
        for kind, h, w in points(clean):
            if kind == "from":
                a = h
                spans["effective_from"] = w
            else:
                b = h if h > start or h == 24 else h + 24
                spans["effective_until"] = w
        m = re.search(
            rf"\b(?:end|ende|until|finish|fertig|schluss)\b[^.;\d]{{0,30}}(?<![\d.,/]){CLOCK.format('a')}", clean, I
        )
        if b is None and m and _marked(m, "a"):
            b = _clock(m, "a")
            spans["effective_until"] = m[0]
        m = re.search(
            rf"\b(?:start\w*|beginn\w*|anfang\w*|come|kommen|los)\b[^.;\d]{{0,30}}(?<![\d.,/]){CLOCK.format('a')}",
            clean,
            I,
        )
        if a is None and m and _marked(m, "a") and (b is None or _clock(m, "a") != b):
            h = _clock(m, "a")
            a = (
                h + 12
                if h < 12 and re.search(r"\babends?\b|\bevening\b|\bnachmittags?\b|\bafternoon\b", clean, I)
                else h
            )
            spans["effective_from"] = m[0]
    m = HOURS.search(clean)
    if m and a is None and b is None:
        n = 0.5 if "halb" in m[1].lower() or "half" in m[1].lower() else _number(m[1])
        if n is not None:
            n = n / 60 if m[2].lower().startswith("min") else n
            both = re.search(
                r"\b(?:alles|everything|whole window|both|beides|gesamte\w* zeitfenster|the window|zeitraum|zeitfenster|shift|verschieb\w*)\b",
                clean,
                I,
            )
            begin = re.search(r"\b(?:start\w*|beginn\w*|begin\w*|anfang\w*)\b", clean, I)
            w = m[0]
            if (
                SHIFT["longer"].search(clean)
                and not SHIFT["later"].search(clean)
                and not SHIFT["earlier"].search(clean)
            ):
                b = stop + n
                spans["effective_until"] = w
            elif SHIFT["shorter"].search(clean):
                b = stop - n
                spans["effective_until"] = w
            elif SHIFT["later"].search(clean) or SHIFT["earlier"].search(clean):
                k = n if SHIFT["later"].search(clean) else -n
                if both or not re.search(r"\b(?:end\w*|finish\w*|fertig|until|bis|schluss)\b", clean, I) and not begin:
                    a, b = start + k, stop + k
                    spans["effective_from"] = spans["effective_until"] = w
                elif begin:
                    a = start + k
                    spans["effective_from"] = w
                else:
                    b = stop + k
                    spans["effective_until"] = w
    fa = None if a is None or abs(a - start) < 1e-6 else _hhmm(a)
    fb = None if b is None or abs(b - stop) < 1e-6 else _hhmm(b)
    for k, v in (("effective_from", fa), ("effective_until", fb)):
        if v is None:
            spans.pop(k, None)
    return fa, fb
