"""rule-based entity detection in Hebrew and English (Author: Agam Cohen).

PERSON, ORG, LOCATION, PROJECT, AMOUNT, DATE, and ORG_TERM from the organisational dictionary.
Works with no model. When DictaBERT is installed (dicta_ner) its hits are merged with these.

Hebrew notes: prefix letters (ו ה ב כ ל מ ש) attach to the next word, so a name or city is
matched after an optional prefix and the prefix is left out of the finding ("בתל אביב" -> "תל אביב").
"""
from __future__ import annotations

import re
from typing import Iterable

from agentguard_contracts import Action, Category, DictionaryTerm

from engine.detect import lexicon as L
from engine.detect.patterns import RawHit

H = "\u05D0-\u05EA"                                   # Hebrew letters
GERESH = "'\"׳״"
HW = rf"[{H}]+(?:[{GERESH}][{H}]+)?[{GERESH}]?"        # Hebrew word, incl. acronyms (נדל"ן) and ושות'
EW = r"[A-Z][a-zA-Z'\-]+"                              # capitalised English word
HWH = rf"{HW}(?:-{HW})*"                                # hyphenated (הראל-דמו)
PFX = rf"(?:(?<=[\s(\[\"'״׳,;:\-–])|^)[{L.HEB_PREFIXES}]{{0,3}}"   # optional Hebrew prefix letters
WB_AFTER = rf"(?![{H}A-Za-z0-9])"


def _alt(words: Iterable[str]) -> str:
    return "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))


PREFIX_COMBOS = {"", "ו", "ה", "ב", "כ", "ל", "מ", "ש", "וב", "ול", "ומ", "וש", "וה", "וכ", "שב", "של", "שמ",
                 "שה", "מה", "בה", "לה", "כש", "וכש", "שכ", "ושב", "ושל", "ומה"}


def _strip_prefix(word: str, known: set[str]) -> str | None:
    """Return the word without Hebrew prefix letters if the remainder is in `known`.
    Only real prefix combinations count ("משאבי" is not "מ"+"ש"+"אבי")."""
    for i in range(0, min(3, len(word) - 1) + 1):
        if word[:i] in PREFIX_COMBOS and word[i:] in known:
            return word[i:]
    return None


# ------------------------------------------------------------------ PERSON
_TOKEN_RE = re.compile(rf"{HWH}|[A-Za-z][A-Za-z'\-\.]*|\d+|[^\s]")   # HWH: בן-שושן is one word


def _tokens(text: str):
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]


def _is_he(tok: str) -> bool:
    return bool(re.match(rf"[{H}]", tok))


_CITY_FIRST_WORDS = {c.split()[0] for c in L.CITIES_HE}


def _surname_like_he(tok: str) -> bool:
    if tok in L.SURNAMES_HE or tok in L.FIRST_NAMES_HE:
        return True
    return (_is_he(tok) and len(tok) >= 2 and tok not in L.STOP_HE
            and not tok.startswith("ה") and not tok.endswith(("ים", "ות"))
            # "וזמן", "ובעיר", "מלהתקשר": a word with prefixes glued on, not a surname (ווקנין, ויצמן are)
            and not (len(tok) >= 5 and tok[0] == "ו" and tok[1] in "בהלמכש")   # ובעיר, ולנספח (not והב)
            and not (len(tok) >= 5 and tok.startswith(("מלה", "לה")))          # מלהתקשר, להלן (not להב, להט)
            and _strip_prefix(tok, _CITY_FIRST_WORDS) is None)


def _strong_surname_he(tok: str) -> bool:
    """Surname from the list, or a gentilic-looking one (ישראלי, מזרחי, אשכנזי)."""
    return tok in L.SURNAMES_HE or (len(tok) >= 4 and tok.endswith("י") and tok not in L.STOP_HE)


# surname endings that ordinary Hebrew words do not have: אברמוביץ, גולדשטיין, פרידמן, קוזלובסקי, רוזנברג
_SURNAME_ENDINGS = ("וביץ", "ביץ'", "ביץ", "וויץ", "סקי", "צקי", "שטיין", "שטין", "ברג", "בורג", "מן", "מאן",
                    "פלד", "ייב", "יאן", "ידזה", "שווילי", "בך", "באום", "ולד", "פלר", "וב")


_SURNAME_PARTICLES = {"בן", "בר", "אבו", "אבן", "בית"}           # first part of a two-word surname


def _known_surname_he(tok: str) -> bool:
    """For a first name that is also a common word ("מתן", "אלון"): a surname from the list, or one with a
    surname-only ending. "שירותי" and "פרטיים" are neither, "גולדשטיין" and "אברמוביץ" are."""
    glued = len(tok) >= 2 and tok[0] == "ו" and tok[1] not in "וי"   # "וזמן" is "and time", ווקנין is a surname
    if tok in L.SURNAMES_HE or (len(tok) >= 4 and tok.endswith(_SURNAME_ENDINGS) and tok not in L.STOP_HE
                                and not glued):
        return True
    # a surname made of a name + י: גבריאלי, אברהמי, דודי ("שירותי" is not: "שירות" is no name)
    return len(tok) >= 4 and tok.endswith("י") and (tok[:-1] in L.FIRST_NAMES_HE or tok[:-1] in L.SURNAMES_HE)


def _persons(text: str) -> list[RawHit]:
    hits: list[RawHit] = []
    toks = _tokens(text)
    n = len(toks)
    for i, (tok, s, e) in enumerate(toks):
        # Hebrew: [prefix]FirstName Surname [Surname2]
        if _is_he(tok):
            first = _strip_prefix(tok, L.FIRST_NAMES_HE)
            if first is None:
                continue
            start = e - len(first)
            j, end, parts = i + 1, e, 1
            while j < n and parts < 3 and _surname_like_he(toks[j][0]) and toks[j][1] - end <= 1:
                if parts == 2 and not _strong_surname_he(toks[j][0]) and toks[j - 1][0] not in _SURNAME_PARTICLES:
                    break                                    # 3rd word only if it looks like a surname (or בן ארי)
                end = toks[j][2]
                parts += 1
                j += 1
            if parts >= 2:
                prev = toks[i - 1][0] if i else ""
                prev2 = toks[i - 2][0] if i > 1 else ""
                context = prev in L.TITLES_HE or prev.rstrip(":") in L.ROLE_WORDS_HE \
                    or (prev == ":" and prev2 in L.ROLE_WORDS_HE)
                # a first name that is also a common word ("מתן שירותי", "חיים פרטיים") needs a title, a role
                # word or a surname from the list: a surname-looking word alone is not enough
                compound = parts == 3 and toks[i + 1][0] in _SURNAME_PARTICLES     # עידן בן ארי
                if first in L.AMBIGUOUS_FIRST_HE and not context and not compound \
                        and not _known_surname_he(toks[i + 1][0]):
                    continue
                conf = 0.85 if context else 0.75
                hits.append(RawHit(start, end, Category.PERSON, conf, "rules", "first name + surname"))
        # English: Title? FirstName Surname
        elif re.match(r"[A-Z]", tok):
            prev = toks[i - 1][0] if i else ""
            if tok in L.FIRST_NAMES_EN or prev in L.TITLES_EN:
                j, end, parts = i + 1, e, 1
                while j < n and parts < 3 and re.fullmatch(EW, toks[j][0]) and toks[j][1] - end <= 1 \
                        and toks[j][0] not in L.ORG_SUFFIXES_EN:
                    end = toks[j][2]
                    parts += 1
                    j += 1
                if parts >= 2:
                    conf = 0.85 if prev in L.TITLES_EN else 0.75
                    hits.append(RawHit(s, end, Category.PERSON, conf, "rules", "english name"))

    # "<title> Name Surname" even with an unknown first name or a surname the lists do not know:
    # מר גדעון שקולניק, עו"ד רונית אלקיים, ד"ר מתניה אפרתי
    titles = _alt(L.TITLES_HE)
    for m in re.finditer(rf"(?:^|(?<=[\s(,]))ו?(?:{titles})\s+(?=(?P<n>{HW}(?:\s+{HWH}){{0,2}}))", text):
        words = list(re.finditer(HWH, m.group("n")))
        keep = []
        for w in words:
            word = w.group(0)
            if word in L.STOP_HE or (keep and word.startswith("ה")) or _strip_prefix(word, set(L.TITLES_HE)):
                break
            if len(keep) == 2 and not _strong_surname_he(word):
                break
            keep.append(w)
        if keep and keep[0].group(0).startswith("ה"):
            continue
        if len(keep) >= 2:
            hits.append(RawHit(m.start("n"), m.start("n") + keep[-1].end(), Category.PERSON, 0.85, "rules",
                               "title + name"))
        elif keep and keep[0].group(0) in L.SURNAMES_HE:                 # "מר כהן"
            hits.append(RawHit(m.start("n"), m.start("n") + keep[0].end(), Category.PERSON, 0.8, "rules",
                               "title + surname"))

    # "<role>: Name Surname" and "Name Surname, ת"ז" even with an unknown first name
    role = _alt(L.ROLE_WORDS_HE)
    for m in re.finditer(rf"(?:^|(?<=[\s(]))(?:{role})\s*:\s*(?P<n>{HW}(?:\s+{HW}){{1,2}})(?=\s*[,.\n(]|$)", text):
        words = m.group("n").split()
        if all(w not in L.STOP_HE for w in words) and not words[0].startswith(("חברת", "ה")):
            hits.append(RawHit(m.start("n"), m.end("n"), Category.PERSON, 0.8, "rules", "role: name"))
    for m in re.finditer(rf"(?P<n>{HW}\s+{HW})\s*,?\s*(?:ת(?:\"\"?|״)ז|ת\.ז|תעודת זהות|מס['׳] זהות)", text):
        w1, w2 = m.group("n").split()
        first = _strip_prefix(w1, L.FIRST_NAMES_HE) or w1
        if w1 not in L.STOP_HE and w2 not in L.STOP_HE:
            s = m.start("n") + (len(w1) - len(first))
            hits.append(RawHit(s, m.end("n"), Category.PERSON, 0.85, "rules", "name before ID"))
    role_en = _alt(L.ROLE_WORDS_EN)
    for m in re.finditer(rf"\b(?:{role_en})\s*:\s*(?P<n>{EW}(?:\s+{EW}){{1,2}})", text):
        hits.append(RawHit(m.start("n"), m.end("n"), Category.PERSON, 0.8, "rules", "role: name (en)"))
    return hits


# ------------------------------------------------------------------ ORG
ORG_ROLE_WORDS = {"לקוח", "ספק", "קבלן", "מזמין", "יצרן", "משווק", "הלקוח", "הספק"}
_ORG_SUF_HE = _alt(L.ORG_SUFFIXES_HE)
_ORG_SUF_EN = _alt(L.ORG_SUFFIXES_EN)


def _orgs(text: str) -> list[RawHit]:
    hits: list[RawHit] = []
    # Hebrew: up to 3 words before בע"מ, cut at a break word or a "חברת"-like head
    for m in re.finditer(rf"(?P<n>(?:{HWH}\s+){{1,3}})(?P<suf>{_ORG_SUF_HE})(?![{H}])", text):
        if '"' not in m.group("suf") and '״' not in m.group("suf") and re.match(r"['׳]?\s*\d", text[m.end():]):
            continue                                       # "בעמ' 5", "בעמ 74": a page, not בע"מ
        words = list(re.finditer(HWH, m.group("n")))
        keep = []
        for w in reversed(words):
            word = w.group(0)
            if word in L.ORG_BREAK_HE or word in L.STOP_HE or _strip_prefix(word, ORG_ROLE_WORDS):
                break
            head = _strip_prefix(word, set(L.ORG_HEADS_HE))
            if head:
                break
            keep.insert(0, w)
        if not keep:
            continue
        s = m.start("n") + keep[0].start()
        hits.append(RawHit(s, m.end("suf"), Category.ORG, 0.9, "rules", "בע\"מ suffix"))
    # English: Capitalised words + Ltd/Inc/...
    for m in re.finditer(rf"(?P<n>(?:{EW}|&)(?:\s+(?:{EW}|&)){{0,3}}),?\s+(?:{_ORG_SUF_EN})(?![A-Za-z])", text):
        end = m.end()
        hits.append(RawHit(m.start("n"), end, Category.ORG, 0.9, "rules", "english company suffix"))
    # "X ושות'" (law / accounting firms)
    for m in re.finditer(rf"(?P<n>{HW}(?:\s+{HW})?)\s+ושות[{GERESH}]", text):
        words = m.group("n").split()
        if words[0] in ("דין", "חשבון") or words[0] in L.STOP_HE:
            words = words[1:]
        if words:
            s = m.end("n") - len(" ".join(words)) if len(words) == 1 else m.start("n")
            hits.append(RawHit(s, m.end(), Category.ORG, 0.8, "rules", "ושות'"))
    # "חברת X [Y]" without a suffix: weaker
    heads = _alt(["חברת", "קבוצת", "עמותת", "בנק", "עיריית", "מועצת", "קופת חולים"])
    for m in re.finditer(rf"{PFX}(?P<h>{heads})\s+(?P<n>{HWH}(?:\s+{HWH}){{0,2}}|{EW}(?:\s+{EW})?)", text):
        words = m.group("n").split()
        generic = bool(words) and words[0] in L.ORG_GENERIC_HE
        if generic:
            # "חברת ביטוח הראל" -> הראל; "חברת חשמל" -> nothing. The word after a kind of company is a name
            # only if it does not look like an adjective or a verb ("חברת ביטוח מוכרת", "חברת חשמל תחבר")
            words = [w for w in words[1:2]
                     if re.fullmatch(r"[א-ת]{2,}", w) and w[0] != "ו" and not w.endswith(("ת", "ים", "ות"))
                     and not (len(w) == 4 and w[0] in "תינ") and w not in L.STOP_HE
                     and w not in L.PROJECT_STOP_HE and w not in L.PROJECT_HEAD_STOP_HE]
        else:
            words = words[:2]
        while words and (words[-1] in L.STOP_HE or words[-1] in L.ORG_BREAK_HE or words[-1] in L.PROJECT_HEAD_STOP_HE):
            words.pop()                                    # "חברת בזק לגבי" -> בזק
        if not words or words[0] in L.STOP_HE or words[0] in L.ORG_GENERIC_HE:
            continue
        if len(words) == 1 and _is_he(words[0]) and len(words[0]) < 4:
            continue        # "חברת בזק": too short to mark everywhere it appears, so the copy would be refused
        if (generic or m.group("h") in ("חברת", "קבוצת", "עמותת")) and words[0].startswith("ה") \
                and not (generic and len(words[0]) >= 4 and words[0] not in L.STOP_HE and len(words) == 1):
            continue                                       # "חברת הביטוח" = a generic noun
        name = " ".join(words)
        n0 = m.start("n") + m.group("n").find(name)
        s = m.start("h") if m.group("h") not in ("חברת", "קבוצת", "עמותת") and not generic else n0
        hits.append(RawHit(s, n0 + len(name), Category.ORG, 0.65, "rules", "head + name"))
    return hits


# ------------------------------------------------------------------ LOCATION
_CITY_HE = _alt(L.CITIES_HE)
_CITY_EN = _alt(L.CITIES_EN)
_STREET_HE = _alt(L.STREET_WORDS_HE)


def _locations(text: str) -> list[RawHit]:
    hits: list[RawHit] = []
    # street address: [ב|מ]רחוב NAME [NAME] NUMBER [, ] [CITY]
    for m in re.finditer(rf"{PFX}(?:{_STREET_HE})\s+(?P<a>(?:{HW}\s+){{1,3}}\d{{1,4}}[א-ה]?"
                         rf"(?:\s*,?\s*(?:{_CITY_HE}))?){WB_AFTER}", text):
        hits.append(RawHit(m.start("a"), m.end("a"), Category.LOCATION, 0.9, "rules", "street address"))
    # address with no street word: "NAME NUMBER, CITY" / "NAME NUMBER CITY"
    for m in re.finditer(rf"(?:^|(?<=[\s,]))(?P<a>{HW}(?:\s+{HW})?\s+\d{{1,4}}\s*,?\s*(?:{_CITY_HE})){WB_AFTER}", text):
        words = m.group("a").split()
        if words[-1] in L.CITY_WORDS_HE:
            continue                                       # "תקרתי 360 מעלות"
        s = m.start("a")
        if _strip_prefix(words[0], set(L.STREET_WORDS_HE)):     # "מרחוב הרצל 10 ..." -> "הרצל 10 ..."
            if len(words) < 4:
                continue
            s = m.start("a") + m.group("a").index(words[1], len(words[0]))
        elif words[0] in L.STOP_HE:
            continue
        hits.append(RawHit(s, m.end("a"), Category.LOCATION, 0.8, "rules", "name number city"))
    # a named station, junction or interchange: תחנת הגפן, מחלף הקריות (not תחנת הדלק, צומת הדרכים)
    for m in re.finditer(rf"{PFX}(?P<a>(?:{_alt(L.PLACE_HEADS_HE)})\s+ה{HW}){WB_AFTER}", text):
        if m.group("a").split()[1] not in L.PLACE_GENERIC_HE:
            hits.append(RawHit(m.start("a"), m.end("a"), Category.LOCATION, 0.7, "rules", "named station"))
    for m in re.finditer(rf"{PFX}(?P<c>{_CITY_HE}){WB_AFTER}", text):
        if m.group("c") in L.CITY_WORDS_HE and re.search(r"\d\s*$", text[:m.start()]):
            continue                                       # "360 מעלות" are degrees, not the town
        if m.group("c") in L.STREET_WORDS_HE and re.match(rf"\s+{HW}\s+\d", text[m.end():]):
            continue                                       # "שדרות רוטשילד 45" is a street, not the city
        hits.append(RawHit(m.start("c"), m.end("c"), Category.LOCATION, 0.75, "rules", "city"))
    for m in re.finditer(rf"\b(?P<c>{_CITY_EN})\b", text):
        hits.append(RawHit(m.start("c"), m.end("c"), Category.LOCATION, 0.75, "rules", "city (en)"))
    for m in re.finditer(rf"\b\d{{1,5}}\s+(?:{EW}\s+){{1,3}}(?:{_alt(L.STREET_WORDS_EN)})", text):
        hits.append(RawHit(m.start(), m.end(), Category.LOCATION, 0.85, "rules", "english street address"))
    return hits


# ------------------------------------------------------------------ PROJECT
def _projects(text: str) -> list[RawHit]:
    hits: list[RawHit] = []
    words = _alt(L.PROJECT_WORDS)
    stop = set(L.STOP_HE) | L.PROJECT_STOP_HE | {"נספח", "סעיף", "שלב", "מס'", "החדש", "הזה", "זה"}
    for m in re.finditer(rf"{PFX}(?:{words})\s+(?P<n>(?:{HW}|\"[^\"]{{2,30}}\"|“[^”]{{2,30}}”)(?:\s+{HW}){{0,1}}"
                         rf"|{EW}(?:\s+{EW}){{0,2}})", text):
        name = m.group("n")
        quoted = re.match(r'"[^"]{2,30}"|“[^”]{2,30}”', name)
        if quoted:
            name = quoted.group(0)                         # 'פרויקט "גשר הזהב" נדחה' -> גשר הזהב
        parts = name.split()
        bare = lambda w: w.strip(GERESH + "“”,.;:")      # noqa: E731  'פרויקט דנן"' -> דנן
        while parts and (bare(parts[-1]) in stop or set(bare(parts[-1])) <= set(L.HEB_PREFIXES)):
            parts.pop()
        if not parts or bare(parts[0]) in stop or parts[0].startswith("ה") and len(parts) == 1:
            continue
        if not quoted and _is_he(parts[0]):
            # an unquoted Hebrew name is "X ה-Y" (שער הנגב, מגדלי הים): one word after "פרויקט" is almost
            # always an ordinary word in contracts (כאמור, במשך, עבודה, בינוי). Single names: quotes or dictionary
            second_ok = parts[1].startswith("ה") and len(parts[1]) >= 3 or parts[1] in L.CITIES_HE \
                if len(parts) == 2 else False                  # שער הנגב, מגדלי הים, נמל חיפה
            if not second_ok \
                    or parts[0][0] == "ו" or parts[0] in L.PROJECT_HEAD_STOP_HE \
                    or (len(parts[0]) >= 6 and parts[0].startswith(("של", "שב", "שה"))):   # שביצועם, שהיקפו
                continue
        name = " ".join(parts).strip('"“”')
        s = text.find(name, m.start("n"))
        hits.append(RawHit(s, s + len(name), Category.PROJECT, 0.75, "rules", "project + name"))
    return hits


# ------------------------------------------------------------------ AMOUNT / DATE
NUM = r"\d{1,3}(?:[,\u202F\u00A0 ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_CUR_AFTER = _alt(L.CURRENCY_AFTER)
_CUR_BEFORE = _alt(L.CURRENCY_BEFORE)
_MAG = _alt(L.MAGNITUDE)
AMOUNT_RE = re.compile(
    rf"(?<![\d.,])(?:"
    rf"(?:{_CUR_BEFORE})\s?(?:{NUM})(?:\s*(?:{_MAG}))?"
    rf"|(?:{NUM})(?:\s*(?:{_MAG}))?\s?(?:{_CUR_AFTER})"
    rf"|(?:{NUM})\s+(?:{_MAG})\s+(?:{_CUR_AFTER})"
    rf")(?![{H}A-Za-z0-9])"
)
_MON_HE = _alt(L.MONTHS_HE)
_MON_EN = _alt(L.MONTHS_EN)
DATE_RE = re.compile(
    rf"(?<![\d/.])(?<!\d-)(?:"
    rf"(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{{2}}"
    rf"|(?:19|20)\d{{2}}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    rf"|(?:0?[1-9]|[12]\d|3[01])\s+(?:[בל])?(?:{_MON_HE})\s+(?:19|20)\d{{2}}"
    rf"|(?:0?[1-9]|[12]\d|3[01])\s+(?:{_MON_EN})\.?,?\s+(?:19|20)\d{{2}}"
    rf"|(?:{_MON_EN})\.?\s+(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?,?\s+(?:19|20)\d{{2}}"
    rf"|(?:[בל])?(?:{_MON_HE})\s+(?:19|20)\d{{2}}"
    rf")(?![\d/.\-]\d)"
)


def _amounts(text: str) -> list[RawHit]:
    return [RawHit(m.start(), m.end(), Category.AMOUNT, 0.9, "regex", "number + currency")
            for m in AMOUNT_RE.finditer(text)]


def _dates(text: str) -> list[RawHit]:
    out = []
    for m in DATE_RE.finditer(text):
        s = m.start()
        if text[s] in "בל" and not text[s:s + 2].isdigit() and text[s + 1:].startswith(tuple(L.MONTHS_HE)):
            s += 1
        out.append(RawHit(s, m.end(), Category.DATE, 0.9, "regex", "date"))
    return out


# ------------------------------------------------------------------ dictionary
def dictionary_hits(text: str, terms: list[DictionaryTerm], *, ignored: bool = False) -> list[RawHit]:
    """Hits of the org dictionary. Terms whose own action is "ignore" give no hit; with ignored=True
    only those terms are matched (the planner and the detector leave their text alone)."""
    hits = []
    for t in terms:
        term = t.term.strip()
        if not term or (t.action == Action.IGNORE) != ignored:
            continue
        flags = re.I if term.isascii() else 0
        for m in re.finditer(rf"{PFX}(?P<t>{re.escape(term)}){WB_AFTER}", text, flags):
            hits.append(RawHit(m.start("t"), m.end("t"), t.category, 0.99, "dictionary", "org dictionary"))
    return hits


def find_entities(text: str) -> list[RawHit]:
    hits = _persons(text) + _orgs(text) + _locations(text) + _projects(text) + _amounts(text) + _dates(text)
    for h in hits:
        # a closing quote mark is never part of a name: '"ישראל ישראלי,דנה לוי"' -> 'דנה לוי'
        # (a quote inside a word stays: בע"מ, נדל"ן; a trailing geresh stays: ושות')
        while h.end - h.start > 1 and text[h.end - 1] in '"״' and h.category not in (Category.AMOUNT,):
            h.end -= 1
        while h.end - h.start > 1 and text[h.start] in '"״':
            h.start += 1
    return [h for h in hits if h.end > h.start]
