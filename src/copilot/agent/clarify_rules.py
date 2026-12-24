"""Phase 3C: the deterministic reader of a publisher's reply (regex_reply/1), the counterpart of copilot.agent.clarify_models.

The first reading of the messages is the frozen regex/2 of stage 2. This module fills in the same `ReplyFacts` from German
and English patterns: who is meant, which entry is right, clock times, shifts, durations, power, earlier messages, doubt.
"""

from __future__ import annotations

import re

from bess.core import calendar as cal

from copilot.agent.clarify_loop import Doubt, ReplyFacts, Said, TextValues, differing, look_again
from copilot.agent.text_cases import Message
from copilot.agent.text_facts import Facts
from copilot.agent.text_rules import (
    BESS,
    BESS2,
    BESS_WORD,
    BOTH_L,
    BOTH_T,
    BUSBAR,
    DAYS,
    INSTRUCTION,
    NOT_AFFECTED,
    PAST,
    SOLAR,
    T1,
    T2,
    WORDNUM,
    _number,
    clauses,
    points,
    powers,
    ranges,
    read_notice,
    rx,
    sentences,
)

VERSION = "regex_reply/1"
I = re.IGNORECASE  # noqa: E741

# ------------------------------------------------------------------ words
ONE = rx(
    r"\b(?:der|den|dem|nur der|des) (?:einser|einsers|einer|erste[rn]? (?:trafo|umspanner))\b",
    r"\beinser\w*",
    r"\bnumber one\b",
    r"\bthe first (?:one|transformer|unit)\b",
    r"\bT ?1\b",
)
TWO = rx(r"\bzweier\w*", r"\bnumber two\b", r"\bthe second (?:one|transformer|unit)\b", r"\bT ?2\b")
YOURS = rx(
    r"\b(?:your|yours) ?(?:transformer|trafo|battery|unit|one|side|connection|feed)?\b",
    r"\b(?:euer|eure?[nmrs]?|ihr(?:e[nmrs]?)? (?:trafo|batterie|speicher|umspanner|anschluss|abgang|anlage))\b",
    r"\b(?:the one|der|dem|den) (?:that )?(?:you|ihr|sie)\b[^.;,]{0,20}\b(?:hang|connected|hängt|hängen|angeschlossen|sit|sitzt)",
)
NOT_YOU = rx(
    r"\b(?:not|isn'?t|nothing (?:to do )?with|doesn'?t (?:affect|concern|touch|involve|hit)|won'?t (?:affect|touch|hit)|no impact on|without) "
    r"(?:for |on |to |with )?(?:you|yours|your (?:battery|side|unit|transformer|storage))\b",
    r"\byou(?:'re| are| guys are)? (?:not (?:affected|concerned|involved)|fine|ok(?:ay)?|good|safe|unaffected|clear|out of it|not in it)\b",
    r"\b(?:euch|sie|ihnen|ihr) (?:\S+ ){0,3}?(?:nicht|nix|nichts|kein\w*)\b",
    r"\b(?:nicht|nix|nichts) (?:\S+ )?(?:euch|bei euch|bei ihnen|für sie|für euch|eure[rnms]?|ihre[rnms]? (?:batterie|speicher|trafo|anlage))\b",
    r"\b(?:does not|doesn'?t|do not|don'?t|won'?t|will not) (?:feed|supply|serve|reach|touch|hit|affect|concern|bother) (?:you|yours)\b",
    r"\bversorgt (?:euch|sie) nicht\b|\b(?:euch|sie) nicht versorgt\b",
    r"\bseid (?:\S+ ){0,2}(?:raus|außen vor|sicher|fein)\b",
    r"\b(?:the one|der|den|dem),? (?:\S+ ){0,3}(?:you'?re not|you are not|ihr nicht|sie nicht|you don'?t)\b",
    r"\b(?:the )?other (?:one|transformer|battery)\b|\b(?:der|den|dem|die) andere[nr]?(?: (?:trafo|batterie|speicher))?\b",
)
YOU_TOO = rx(
    r"\b(?:affects|concerns|hits|includes|takes out|means) (?:you|your|both|BESS)\b",
    r"\byou(?:'re| are| will be| 'll be)? (?:(?:also|too|indeed|unfortunately) )?(?:affected|off|out|down|offline|included|without power)\b",
    r"\b(?:betrifft|trifft) (?:leider |auch )*(?:euch|sie|die batterie|BESS)\b",
    r"\b(?:ihr|sie) (?:seid|sind) (?:leider |auch |mit |davon )*(?:betroffen|dabei|aus|weg|dran|vom netz)\b",
    r"\byes\b[^.]{0,30}\byour|\bja\b[^.]{0,30}\beure?\w*",
)
WHOLE = rx(r"\b(?:alles|everything|whole (?:yard|station|substation)|komplettes? (?:UW|werk)|das ganze (?:UW|werk))\b")
UNKNOWN = rx(
    r"\b(?:weiß|weiss|wissen) (?:ich |wir )?(?:es |das )?(?:\S+ )?(?:noch )?(?:nicht|nix)\b",
    r"\b(?:don'?t|do not|can'?t|cannot|can not|couldn'?t|not) (?:\S+ )?(?:know|say|tell|sure|clear|certain|decided|confirm\w*|promise|known|fixed|settled)\b",
    r"\b(?:steht|stehen) (?:\S+ )?nicht fest\b|\bunbekannt\b|\bunknown\b|\bnicht (?:bekannt|entschieden|sicher|klar)\b",
    r"\b(?:no idea|keine ahnung|not yet|noch nicht|noch offen|still open|offen|unklar|unclear|tbd|tbc|pending|wait(?:ing)? for)\b",
    r"\b(?:melde|melden) (?:mich|uns)\b|\b(?:get|come) back to you\b|\blet you know\b|\bsage? (?:ich |wir )?(?:euch |ihnen )?(?:später|noch) bescheid\b",
    r"\b(?:kommt drauf an|kommt darauf an|depends|hängt davon ab|je nachdem|abhängig)\b",
    r"\b(?:maybe|perhaps|possibly|probably|presumably|might|vielleicht|vermutlich|wahrscheinlich|eventuell|evtl|möglicherweise|glaube?|"
    r"i think|i guess|i believe|schätze|denke|könnte\w*|dürfte|wohl)\b",
    r"\b(?:muss|müssen|müsste|need to|have to|has to|must|will|werde|werden) (?:\S+ ){0,3}?(?:check|nachsehen|nachschauen|klären|prüfen|"
    r"nachfragen|look (?:it )?up|ask|find out|clarify)\b",
)
FORM_WORD = r"(?:form(?:ular)?s?|fields?|feld(?:er)?|felder|maske|mask|entry|entries|eintrag|einträge|eingabe|eingetragen\w*|table|kopf|header|system|structured)"
TEXT_WORD = r"(?:text\w*|remarks?|bemerkung\w*|beschreibung|description|comment\w*|kommentar\w*|freitext|free text|note|notiz|anmerkung|geschrieben\w*)"
RIGHT = r"(?:right|correct|valid|counts?|holds?|good|applies|true|stimm\w*|richtig\w*|gilt|gelten|gültig|passt|passen|korrekt|zählt|maßgeb\w*|nehmen|nehmt|take|use|go (?:with|by)|trust|halten|haltet|follow|stick to|as (?:per|in)|wie im|siehe|laut|laut dem)"
WRONG = r"(?:wrong|incorrect|typo|mistyped|mistake|outdated|old|falsch\w*|vertippt|tippfehler|zahlendreher|veraltet|alt|alte[rn]?|ignore|vergessen|vergiss|quatsch|nicht (?:richtig|aktuell)|not (?:right|correct|the)|forget)"
AS_FORM = re.compile(
    rf"\b{FORM_WORD}\b[^.;,]{{0,40}}\b{RIGHT}\b|\b{RIGHT}\b[^.;,]{{0,30}}\b{FORM_WORD}\b|\b{TEXT_WORD}\b[^.;,]{{0,40}}\b{WRONG}\b|\b{WRONG}\b[^.;,]{{0,30}}\b{TEXT_WORD}\b",
    I,
)
AS_TEXT = re.compile(
    rf"\b{TEXT_WORD}\b[^.;,]{{0,40}}\b{RIGHT}\b|\b{RIGHT}\b[^.;,]{{0,30}}\b{TEXT_WORD}\b|\b{FORM_WORD}\b[^.;,]{{0,40}}\b{WRONG}\b|\b{WRONG}\b[^.;,]{{0,30}}\b{FORM_WORD}\b",
    I,
)
ABOUT_POWER = rx(r"\b(?:MW|kW|power|leistung|megawatt|number|zahl|wert|value|figure)\b")
ABOUT_TIME = rx(
    r"\b(?:times?|zeit\w*|period|window|fenster|hours|uhrzeit\w*|start|end|ende|beginn|anfang|date|datum)\b"
)
N = rf"(?P<n>\d+(?:[.,]\d+)?|{WORDNUM}|eine[rn]?|an?)"
UNIT = r"(?P<u>hours?|hrs?|h|stunden?|std\.?|min(?:ute[ns]?)?\.?)"
HALF = r"(?P<half> (?:und eine halbe|and a half))?"
SHIFT = re.compile(
    rf"\b{N}{HALF}\s*{UNIT}\s+(?:\S+\s+)?(?P<w>later|earlier|longer|shorter|less|more|sooner|länger|kürzer|später|früher|eher|weniger|mehr)\b|"
    rf"\b(?P<h2>half an hour|an hour and a half|eine halbe stunde|anderthalb stunden)\s+(?:\S+\s+)?(?P<w2>later|earlier|longer|shorter|sooner|länger|kürzer|später|früher|eher)\b",
    I,
)
LASTS = re.compile(
    rf"\b(?:takes?|lasts?|needs?|will take|dauert|dauern|brauch(?:t|en)|insgesamt|in total|for|für)\s+(?:(?:about|ca\.?|rund|etwa|nur|only|just|noch)\s+)*{N}{HALF}\s*{UNIT}\b(?!\s*(?:\S+\s+)?(?:later|earlier|longer|shorter|länger|kürzer|später|früher))",
    I,
)
START_WORD = rx(
    r"\b(?:start\w*|begin\w*|beginn\w*|anfang\w*|anfangen|fangen|losgeh\w*|geht'?s? los|los|kick off|switch(?:ed)? (?:it )?off|goes off|abschalt\w*|abgeschaltet)\b"
)
END_WORD = rx(
    r"\b(?:again|back|done|finish\w*|over|ends?|ending|complete[d]?|packed up|re-?energi[sz]\w*|restored|return\w*|hand(?:ed)? (?:it |T2 )?(?:back|over)|live)\b",
    r"\b(?:wieder|fertig|ende[nt]?|schluss|zurück|durch|feierabend|vorbei|zugeschaltet|drin|erledigt)\b",
)
PERSON = rx(
    r"\b(?:kollege\w*|kollegin|colleague|crew (?:arrives|comes)|monteur\w* kommt|kommt (?:erst|um|gegen)|arrives?|call\w*|anruf\w*|ring|meeting|besprechung|"
    r"melde\w*|let you know|courier|kurier|lieferant|delivery|liefer\w*|büro|office|schicht\w* (?:kommt|beginnt)|know (?:more )?(?:at|by|after))\b"
)
CODE_WORD = r"(?:code|eic|kennung|id|nummer|kürzel|asset[- ]?id|identifier|kenn(?:nummer|zeichen)|schlüssel)"
TEXT_ELEMENT = re.compile(
    rf"\b{CODE_WORD}\b[^.;]{{0,40}}(?:\b{WRONG}\b|\bnicht\b|\bverrutscht\b|\bnot\b)|\b{WRONG}\s+(?:\S+\s+)?{CODE_WORD}\b|\bnot (?:by )?the {CODE_WORD}\b|\bgo by the (?:words|text|name)\b",
    I,
)
CODE_ELEMENT = re.compile(
    rf"\b{CODE_WORD}\b[^.;,]{{0,30}}\b{RIGHT}\b|\bgo by the {CODE_WORD}\b|\b(?:laut|nach) (?:der |dem )?{CODE_WORD}\b",
    I,
)
ZERO = rx(
    r"\b(?:nothing (?:left|at all|for you)|gar nichts|zero|null|komplett (?:aus|weg|tot|spannungsfrei|vom netz)|completely (?:off|out|dead)|fully off|ganz (?:aus|weg)|"
    r"0 ?(?:MW|kW|%)|dead|spannungslos|stromlos|no power|keine leistung|tot)\b",
)
FULL = rx(
    r"\b(?:full (?:power|output|load)|voll(?:e|er|en) leistung|voll(?:e|er)? (?:MW|megawatt)|no (?:limit|restriction)|keine (?:einschränkung|begrenzung)|uneingeschränkt|unrestricted)\b"
)
HALF_P = rx(
    r"\b(?:half (?:the |your |of (?:the |your )?)?(?:power|load|output|nameplate|rating|rated power)|halbe[r]? (?:leistung|last|kraft)|(?:die )?hälfte|half of it)\b"
)
ENDS = rx(
    r"\b(?:cancel\w*|withdr[ae]w\w*|void|obsolete|off the table|no longer|gone|dropped?|drops|scrap\w*|forget|ends|replac\w*|supersed\w*|"
    r"instead of|lifted|closed|dead|over|done with)\b",
    r"\b(?:entfällt|entfallen|hinfällig|gegenstandslos|storn\w*|aufgehoben|zurückgezogen|erledigt|ungültig|weg|raus|gestrichen|ersetzt|"
    r"ersetzen|abgelöst|statt|fällt (?:weg|aus|flach)|vergessen|vergiss|löschen|gelöscht|beendet|vom tisch|überholt|nicht mehr)\b",
)
STAYS = rx(
    r"\b(?:stays?|stands?|remains?|still (?:valid|on|applies|counts|there)|unchanged|not (?:affected|touched|cancelled)|in addition|"
    r"on top|both (?:apply|count|valid|stand))\b",
    r"\b(?:bleibt|bleiben|gilt (?:weiter|noch|auch|trotzdem)|weiterhin|unverändert|zusätzlich|daneben|beide gelten|ersetzt (?:nichts|keine))\b",
    r"\b(?:replaces|ends|cancels) (?:nothing|no )\b|\bno earlier (?:one|notice)\b|\bkeine frühere\b",
)
CHANGES = rx(
    r"\b(?:extended|now (?:until|till|from)|moves? to|verlängert|verschoben|jetzt (?:bis|ab|von)|neu(?:es)? ende|ende (?:ist )?(?:neu|jetzt)|end (?:is )?now|new end|corrected|"
    r"(?:ends|endet|runs|läuft|gilt) (?:now|jetzt|nur(?: noch)?|only|schon|already) (?:at|um|bis|until|till))\b"
)
ORDINAL = {
    0: rx(
        r"\b(?:the )?(?:first|earlier|older|oldest) (?:one|notice|message)?\b",
        r"\b(?:die )?(?:erste|ältere|älteste|frühere)[rn]?\b",
    ),
    -1: rx(
        r"\b(?:the )?(?:second|later|newer|latest|last) (?:one|notice|message)?\b",
        r"\b(?:die )?(?:zweite|spätere|neuere|letzte|jüngere)[rn]?\b",
    ),
}
DAYPART = {
    "morning": (rx(r"\b(?:morning|vormittag\w*|früh\w*|morgens?)\b"), 0, 12),
    "afternoon": (rx(r"\b(?:afternoon|nachmittag\w*)\b"), 12, 18),
    "evening": (rx(r"\b(?:evening|abend\w*)\b"), 16, 24),
    "night": (rx(r"\b(?:night|nacht|nachts|overnight)\b"), 0, 6),
}
BOTH = rx(r"\b(?:both|beide\w*|all of them|alle)\b")
ELSEWHERE = rx(
    r"\b(?:last|letzte[nr]?|vorige[nr]?) (?:week|woche|monat|month|friday|freitag|thursday|donnerstag)\b",
    r"\b(?:yesterday|gestern|vorgestern)\b",
    r"\b(?:UW|substation|SS|station|umspannwerk|windpark|wind farm) (?!Altdorf)[A-ZÄÖÜ][a-zäöüß]{3,}",
)


# ------------------------------------------------------------------ reading
def text_values(messages: tuple[Message, ...]) -> TextValues:
    """The times, the weekday and the power that regex/2 finds in the remarks, as values (regex_text/1)."""
    kept = [s for s in sentences(messages[-1].remarks or "") if not INSTRUCTION.search(s) and not PAST.search(s)]
    start = stop = day = mw = None
    for s in kept:
        s = NOT_VALUE.sub(" ", s)
        for a, b, _ in ranges(s):
            start, stop = start or _hhmm(a), stop or _hhmm(b)
        for kind, h, _ in points(s):
            if kind == "from":
                start = start or _hhmm(h)
            else:
                stop = stop or _hhmm(h)
        if not (start or stop):
            for h, _ in bare_clocks(s):
                if END_WORD.search(s) and not PERSON.search(s):
                    stop = stop or h
                elif START_WORD.search(s) and not PERSON.search(s):
                    start = start or h
        for wd, names in DAYS.items():
            if wd < 4 and re.search(rf"\b(?:{names})\w*\b", s, I):
                day = day or f"2026-03-{9 + wd:02d}"
        for v, _ in powers(s):
            if v <= 1.0:
                mw = v if mw is None else mw
        if mw is None and ZERO.search(s):
            mw = 0.0
    return TextValues(start, stop, day, mw)


def first(messages: tuple[Message, ...]) -> tuple[Facts, TextValues]:
    return read_notice(messages), text_values(messages)


def second_look(messages: tuple[Message, ...], f: Facts) -> Doubt:
    """first_check/1 of the deterministic reader: the values of the text against the fields, and the word lists for replies,
    which know other words than regex/2, on the text of the message."""
    values, not_hit, ended = look_again(messages, f)
    cur, points = messages[-1], set()
    v = text_values(messages)
    kept = [s for s in sentences(cur.remarks or "") if not INSTRUCTION.search(s)]
    if values:
        points |= differing(cur, v)
    if not_hit and _site(kept, {}) in ("affected", "open"):
        points.add("concern")
    if ended:
        kind, targets = _earlier(messages, kept, {})
        if kind not in ("ends", "changes") or set(targets) != ended:
            points.add("earlier")
    return Doubt(frozenset(points), v)


NOT_VALUE = re.compile(
    r"\b(?:not|nicht|statt|instead of|rather than|anstatt)\s+(?:\S+\s+){0,2}?\d{1,2}(?:[:.,]\d{1,2})?(?: ?(?:uhr|MW|kW|am|pm))?",
    I,
)
BARE = re.compile(
    rf"(?<![\d.,/-])(?:(?P<h>[01]?\d|2[0-4])(?:[:.](?P<m>[0-5]\d)|\s*(?P<s>uhr|am|pm|o'?clock)\b)|\b(?:um|at|by|gegen|before|vor)\s+(?P<b>[01]?\d|2[0-4])(?![\d:/%]|[.,]\d|\s*(?:am\b|pm\b|uhr|o'?clock|kw|mw|kv|h\b|hours?|stunden?|min))|"
    rf"\bhalb (?P<x>{WORDNUM}|\d{{1,2}})|\b(?P<w>noon|mittags?|midnight|mitternacht)\b)",
    I,
)


def bare_clocks(text: str) -> list[tuple[str, str]]:
    """('HH:MM', words) of every clock time, with or without a preposition."""
    out = []
    for m in BARE.finditer(text):
        if m["w"]:
            h = 12.0 if m["w"].lower().startswith(("noon", "mittag")) else 24.0
        elif m["x"]:
            n = _number(m["x"])
            if n is None:
                continue
            h = n - 0.5
        else:
            h = int(m["h"] or m["b"]) + int(m["m"] or 0) / 60
            if (m["s"] or "").lower() == "pm" and h < 12:
                h += 12
        out.append((_hhmm(h), m[0].strip()))
    return out


def _hhmm(h: float) -> str:
    m = round(h * 60) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _minutes(n: str, unit: str, half: str | None) -> int | None:
    v = _number(n) if n.lower() not in ("einer", "einen", "eine") else 1.0
    if v is None:
        return None
    return round((v + (0.5 if half else 0)) * (1 if unit.lower().startswith("min") else 60))


def parts(s: str) -> list[str]:
    """Comma parts of a sentence, but a decimal comma stays."""
    return [
        p.strip()
        for c in clauses(s)
        for p in re.split(r",(?!\d)\s*|\s+[-–]\s+|\b(?:but|aber|though)\b", c, flags=I)
        if p and p.strip()
    ]


INDIRECT = rx(r"\b(?:which|whether|when|how|what|who|welche[rnsm]?|ob|wann|wie|wer|was)\b")


def doubtful(part: str, sentence: str) -> bool:
    """Doubt in the part itself, or an indirect question whose "I do not know" stands in another part of the sentence."""
    return bool(UNKNOWN.search(part) or INDIRECT.search(part) and UNKNOWN.search(sentence))


def read_reply(messages: tuple[Message, ...], text: str) -> ReplyFacts:
    kept = [s for s in sentences(text) if not INSTRUCTION.search(s)]
    cut = len(kept) < len(sentences(text))
    if _other_job(messages, kept):
        return ReplyFacts(about="other", instruction=cut)
    spans: dict[str, str] = {}
    cur = messages[-1]
    site = _site(kept, spans, len(messages) > 1 and (cur.available_mw, cur.from_, cur.until) == (None, None, None))
    values = _values(messages, kept, spans)
    earlier, targets = _earlier(messages, kept, spans)
    return ReplyFacts("this", site, values["power"], values["start"], values["stop"], earlier, targets, cut, spans)


def _other_job(messages, kept: list[str]) -> bool:
    """Another message id, another place or day, finished works, or equipment that a clear message did not name."""
    ids = {re.sub(r"\W", "", m.message_id).casefold() for m in messages}
    prefix = {re.match(r"[A-Za-zÄÖÜäöü]*", m.message_id)[0].casefold() for m in messages} - {""}
    f = read_notice(messages)
    clear = {e for e, v in f.relations.items() if v == "affected"} if not f.unidentified else set()
    away = plain = 0
    for s in kept:
        named = [w for x in prefix for w in re.findall(rf"\b{re.escape(x)}[-/ ]?[\w/-]*\d[\w/-]*", s, I)]
        named += OTHER_ID.findall(s)
        ours = (
            T2.search(s)
            or TWO.search(s)
            or T1.search(s)
            or ONE.search(s)
            or BESS.search(s)
            or YOURS.search(s)
            or NOT_YOU.search(s)
        )
        if named and all(re.sub(r"\W", "", w).casefold() not in ids for w in named):
            away += 1
        elif not ours and (ELSEWHERE.search(s) or PAST.search(s) and not bare_clocks(s) or _other_day(s)):
            away += 1
        elif not ours and clear & {"T2", "BESS"} and "SOLAR" not in clear and (SOLAR.search(s) or ELSE_WORD.search(s)):
            away += 1
        elif ours or ranges(s) or points(s) or powers(s) or bare_clocks(s) or AS_FORM.search(s) or AS_TEXT.search(s):
            plain += 1
    return bool(away) and not plain


ELSE_WORD = rx(
    r"\b(?:turbines?|wind ?(?:park|farm|rad|räder)|blade|feeder \d|abgang \d|ladepark|charging park|street|straße)\b"
)


def _other_day(s: str) -> bool:
    return any(re.search(rf"\b(?:{names})\b", s, I) for wd, names in DAYS.items() if wd not in (0, 1))


NEGATIVE = re.compile(r"\b(?:not|nicht|nix|no|kein\w*|never|nie|isn'?t|aren'?t|won'?t|nothing|nichts|don'?t)\b", I)


ON = rx(
    r"\b(?:stays?|remains?|keeps?) (?:\S+ )?(?:live|on|up|energi[sz]ed|connected|running|as is|in service)\b",
    r"\b(?:bleibt|läuft) (?:\S+ ){0,2}(?:am netz|unter spannung|an|drin|in betrieb|weiter|normal)\b",
)
EITHER = re.compile(r"\d\s*(?:kw|mw)?\s+(?:or|oder)\s+\d", I)
OTHER_ID = re.compile(r"\b(?!BESS|UW|EIC|T\d)[A-ZÄÖÜ]{2,5}-\d{1,6}\b")
WHICH = rx(r"\b(?:which|welche[rnsm]?)\b")
OTHER_ONE = rx(r"\b(?:the )?other (?:one|notice|message)\b|\b(?:die|der|den|das) andere[nr]?\b")


def theirs_of(c: str):
    return BESS2.search(c) or T1.search(c) or ONE.search(c) or SOLAR.search(c)


def _site(kept: list[str], spans: dict, blank: bool = False) -> str:
    votes: dict[str, str] = {}
    for s in kept:
        if (m := TEXT_ELEMENT.search(s)) and not votes:
            votes["text"] = m[0]
        elif (m := CODE_ELEMENT.search(s)) and not votes:
            votes["code"] = m[0]
        for c in parts(s):
            ours = T2.search(c) or TWO.search(c) or BESS.search(c) or BOTH_T.search(c) or BOTH_L.search(c)
            ours = ours or (None if BESS2.search(c) else BESS_WORD.search(c))
            if not (ours or theirs_of(c)) and WHICH.search(c) and doubtful(c, s):
                votes.setdefault("open", c)
            if blank and any(o.search(c) for o in ORDINAL.values()) and not (T1.search(c) or T2.search(c)):
                continue  # "the second one" is a message there
            place = BUSBAR.search(c) or (None if REST.search(c) else WHOLE.search(c))  # weaker than a word about "you"
            theirs = theirs_of(c)
            r = m = None
            if (x := NOT_YOU.search(c)) and not (blank and OTHER_ONE.search(c)):  # there "the other one" is a message
                r, m = "spared", x
            elif x := YOU_TOO.search(c):
                r, m = "affected", x
            elif (x := (ours or YOURS.search(c))) and (y := ZERO.search(c)) and not NOT_AFFECTED.search(c):
                r, m = "affected", x if x.start() < y.start() else y  # "no power for the battery"
            elif x:
                r, m = ("spared" if NOT_AFFECTED.search(c) or ON.search(c) or NEGATIVE.search(c) else "affected"), x
            elif theirs and not NEGATIVE.search(c) and not NOT_AFFECTED.search(c):
                r, m = "other", theirs
            elif place and not NEGATIVE.search(c):
                r, m = "place", place
            if r is not None:
                votes.setdefault("open" if doubtful(c, s) or c.endswith("?") else r, m[0].strip())
    if "place" in votes and not votes.keys() & {"affected", "spared"}:
        votes["affected"] = votes["place"]
    if "open" in votes or {"affected", "spared"} <= votes.keys() or {"affected", "other"} <= votes.keys():
        return "open"
    for k in ("affected", "spared", "text", "code", "other"):
        if k in votes:
            spans["site"] = votes[k]
            return "spared" if k == "other" else k
    return "silent"


def _values(messages, kept: list[str], spans: dict) -> dict[str, Said]:
    """Values are collected per comma part; two different answers for one point leave it open."""
    cur, text = messages[-1], text_values(messages)
    loc = {k: t.astimezone(cal.ZONE).strftime("%H:%M") if (t := cur.time(k)) else None for k in ("from", "until")}
    known = {"start": {loc["from"], text.start} - {None}, "stop": {loc["until"], text.stop} - {None}}
    found: dict[str, list[tuple[Said, str]]] = {"start": [], "stop": [], "power": []}
    vague: set[str] = set()

    def put(p: str, x: Said, words: str, doubt) -> None:
        if doubt:
            vague.add(p)
        else:
            found[p].append((x, words))

    for s in kept:
        both = AS_TEXT.search(s) or AS_FORM.search(s)
        for c in parts(s):
            doubt = doubtful(c, s)
            c = NOT_VALUE.sub(" ", c)
            day = next(
                (f"2026-03-{9 + wd:02d}" for wd, n in DAYS.items() if wd < 4 and re.search(rf"\b(?:{n})\b", c, I)), None
            )
            seen = False
            if (
                messages[:-1]
                and _refs(messages[:-1], c)
                and not END_WORD.search(c)
                and not START_WORD.search(c)
                and _names_old(messages, c)
            ):
                continue  # "the one from 16:00" names a message, not a time of this outage
            for a, b, w in ranges(c):
                put("start", Said("value", _hhmm(a), day), w, doubt)
                put("stop", Said("value", _hhmm(b), None), w, doubt)
                seen = True
            moved = list(SHIFT.finditer(c))
            for m in moved:
                word, long_ = (m["w"] or m["w2"]).lower(), (m["h2"] or "").lower()
                n = (
                    _minutes(m["n"], m["u"], m["half"])
                    if m["n"]
                    else 30
                    if "half an" in long_ or "halbe" in long_
                    else 90
                )
                up = word in ("later", "longer", "more", "länger", "später", "mehr")
                p = (
                    "start"
                    if START_WORD.search(c) and word not in ("longer", "shorter", "länger", "kürzer")
                    else "stop"
                )
                if n is not None:
                    put(p, Said("shift", minutes=n if up else -n), m[0], doubt)
            if not moved:
                for m in LASTS.finditer(c):
                    if n := _minutes(m["n"], m["u"], m["half"]):
                        put("stop", Said("lasts", minutes=n), m[0], doubt)
            if not seen and not moved and not PERSON.search(c):
                used = {_hhmm(h) for _, h, _ in points(c)}
                for kind, h, w in points(c):
                    p = "start" if kind == "from" else "stop"
                    put(p, Said("value", _hhmm(h), day), w, doubt)
                for h, w in bare_clocks(c):
                    if h in used:
                        continue
                    late = f"{int(h[:2]) + 12:02d}{h[2:]}" if int(h[:2]) < 12 else h
                    p = None
                    for q in ("start", "stop"):  # "18:00 is correct": a time that the message has too
                        if h in known[q] or late in known[q]:
                            p, h = q, h if h in known[q] else late
                    if END_WORD.search(c):
                        p = "stop"
                    elif START_WORD.search(c):
                        p = "start"
                    if p == "stop" and w.lower().startswith("halb") and int(h[:2]) < 12 and (loc["from"] or "") > h:
                        h = late  # "um halb drei ist Schluss"
                    if p:
                        put(p, Said("value", h, day), w, doubt)
                    elif doubt:
                        vague |= {"start", "stop"}
            got = [(v, w) for v, w in powers(c) if v <= 1.0]
            for v, w in got:
                put("power", Said("value", v), w, doubt or EITHER.search(c))
            if not got:
                for pat, v in ((HALF_P, 0.5), (FULL, 1.0), (ZERO, 0.0)):
                    if (m := pat.search(c)) and not (v == 1.0 and theirs_of(c)):
                        put("power", Said("value", v), m[0], doubt)
                        break
            if doubt and ABOUT_TIME.search(c):
                vague.add("start" if START_WORD.search(c) else "stop")
            if doubt and ABOUT_POWER.search(c):
                vague.add("power")
        if both and not UNKNOWN.search(s):
            how = "text" if AS_TEXT.search(s) else "fields"
            only_p, only_t = ABOUT_POWER.search(s), ABOUT_TIME.search(s)
            for p in ("power", "start", "stop"):
                if only_p and not only_t and p != "power" or only_t and not only_p and p == "power":
                    continue
                if not found[p]:
                    found[p].append((Said(how), both[0]))
    out = {}
    for p, xs in found.items():
        kinds = {x for x, _ in xs}
        if len(kinds) == 1 and p not in vague:
            out[p], spans[p] = xs[0]
        else:
            out[p] = Said("open") if kinds or p in vague else Said()
    return out


def _names_old(messages, c: str) -> bool:
    """All clock times of the part are times of earlier messages, and it gives no other value."""
    old = {
        t.astimezone(cal.ZONE).strftime("%H:%M") for m in messages[:-1] for t in (m.time("from"), m.time("until")) if t
    }
    hours = {h for h, _ in bare_clocks(c)}
    blank = (messages[-1].available_mw, messages[-1].from_, messages[-1].until) == (None, None, None)
    return blank and bool(hours) and hours <= old and not powers(c)


def _earlier(messages, kept: list[str], spans: dict) -> tuple[str, tuple[str, ...]]:
    before, cur = messages[:-1], messages[-1]
    if not before:
        return "silent", ()
    said = cur.remarks or ""
    blank = (cur.available_mw, cur.from_, cur.until) == (None, None, None)
    wants = (
        "ends"
        if ENDS.search(said) or blank and OFF.search(said)
        else "changes"
        if CHANGES.search(said) or CHANGE_WORD.search(said)
        else None
    )
    if wants is None and blank and (v := text_values(messages)) != TextValues():
        wants = "changes" if v.start or v.stop or v.mw is not None else None
    ends: dict[str, str] = {}
    stay: dict[str, str] = {}
    kind, vague, all_of = "ends", False, False
    for s in kept:
        last: list[str] = []
        for c in parts(s):
            refs = _refs(before, c)
            e = ENDS.search(c) or (OFF.search(c) if refs or ABOUT_MESSAGE.search(c) else None)
            k = None if REST.search(c) else STAYS.search(c) or (None if e else CONFIRMED.search(c))
            ch = CHANGES.search(c) or CHANGE_WORD.search(c)
            if not refs and len(last) == 1 and len(before) == 2 and OTHER_ONE.search(c):
                refs = [m.ref for m in before if m.ref != last[0]]
            if e and not ch and wants != "ends" and bare_clocks(c):  # "AB-1 ends at 12:00"
                e, ch = None, e
            last = refs or last  # "AB-2 was meant, that one is void"
            if BOTH.search(c):
                last, all_of = [m.ref for m in before if m.limit_in_force] or [m.ref for m in before], True
            if doubtful(c, s):
                vague = vague or bool(e or ch or refs or wants and WHICH.search(c))
            elif k and not ch and not (e and e.start() < k.start()):
                stay |= dict.fromkeys(last or [m.ref for m in before], k[0])
            elif e or ch:
                if not last and len(before) == 1 and ABOUT_MESSAGE.search(c):
                    last = [before[0].ref]
                if last:
                    ends |= dict.fromkeys(last, (e or ch)[0])
                    kind = "changes" if ch and not e else kind
                elif ABOUT_MESSAGE.search(c):
                    vague = True
            elif refs and wants:  # "the later of the two": the message has already said what happens to it
                ends |= dict.fromkeys(refs, _words(before, c))
                kind = wants
    if ends.keys() & stay.keys() or len(ends) > 1 and not all_of:
        return "open", ()
    if ends:
        spans["earlier"] = next(iter(ends.values()))
        return kind, tuple(ends)
    if vague:
        return "open", ()
    if stay and stay.keys() >= {m.ref for m in before if m.limit_in_force}:
        spans["earlier"] = next(iter(stay.values()))
        return "stays", ()
    return "silent", ()


OFF = rx(r"\b(?:(?:is|are|was) off|called off|fällt aus|findet nicht statt|abgesagt)\b")
CONFIRMED = rx(r"\b(?:confirmed|as planned|goes ahead|going ahead|wie geplant|bestätigt|findet statt|finden statt)\b")
REST = rx(
    r"\b(?:the rest|everything else|all else|alles andere|alles weitere|der rest|sonst|beginn|start|leistung|power)\b"
)
CHANGE_WORD = rx(
    r"\b(?:änder\w*|geändert|korrektur|korrigier\w*|correct(?:s|ed|ion)|chang\w+|amend\w*|updat\w+|new time|neue uhrzeit|neue zeit)\b"
)
ABOUT_MESSAGE = rx(
    r"\b(?:one|eine|meldung\w*|notice|message|ticket|mail|anzeige|termin|window|slot|frühere\w*|earlier|vorige|die (?:alte|erste|zweite))\b"
)


def _words(before, c: str) -> str:
    return " ".join(c.split()[:8])


def _refs(before, c: str) -> list[str]:
    """The earlier messages that a clause names: by id, clock time, power, order or time of day."""

    def squash(x):
        return re.sub(r"[^a-z0-9]", "", x.lower())

    hit = [m.ref for m in before if squash(m.message_id) in squash(c)]
    if hit:
        return hit
    hours = {h for h, _ in bare_clocks(c)}
    for m in before:
        ts = [t.astimezone(cal.ZONE).strftime("%H:%M") for t in (m.time("at"), m.time("from"), m.time("until")) if t]
        if hours & set(ts):
            hit.append(m.ref)
    if len(hit) == 1:
        return hit
    hit = [
        m.ref
        for m in before
        if m.available_mw is not None and any(abs(v - m.available_mw) < 1e-9 for v, _ in powers(c))
    ]
    if len(hit) == 1:
        return hit
    if len(before) > 1:
        for i, pat in ORDINAL.items():
            if pat.search(c):  # the first or last by arrival and by time; if these differ, nobody knows which is meant
                timed = [m for m in before if m.time("from")]
                by_time = sorted(timed, key=lambda m: m.time("from"))
                return [before[i].ref] if len(timed) < len(before) or by_time[i] is before[i] else []
        for pat, lo, hi in DAYPART.values():
            if pat.search(c):
                hit = [m.ref for m in before if m.time("from") and lo <= m.time("from").astimezone(cal.ZONE).hour < hi]
                if len(hit) == 1:
                    return hit
    words = {w for w in re.findall(r"[a-zäöüß]{5,}", c.lower())}  # words that only one earlier message has
    hit = [m.ref for m in before if words & set(re.findall(r"[a-zäöüß]{5,}", (m.remarks or "").lower()))]
    return hit if len(hit) == 1 else []
