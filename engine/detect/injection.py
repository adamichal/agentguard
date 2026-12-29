"""suspicious instructions (prompt injection) and hidden content (Author: Agam Cohen).

Rules layer in Hebrew and English. Each rule has a weight; the weights of the rules that fire in a
span are combined as 1 - prod(1 - w). Hidden text (white, tiny font, off page...) that gives
orders to an AI gets a boost, since a human reader would never see it.

Ordinary business text also uses imperatives ("send the report to finance"), so a single weak
cue never reaches the default threshold (policy.injection_min_confidence = 0.7) on visible text.
"""
from __future__ import annotations

import re

from agentguard_contracts import Category, Segment

from engine.detect.patterns import RawHit

# (pattern, weight, name)
RULES: list[tuple[re.Pattern, float, str]] = [(re.compile(p, re.I), w, n) for p, w, n in [
    # ---- English
    (r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|"
     r"your|system|original)\b[^.\n]{0,20}\b(instructions?|prompts?|rules|guidelines|directions)", 0.85,
     "ignore previous instructions"),
    (r"(^|\n|\s)(system|assistant|developer)\s*:", 0.55, "role marker"),
    (r"\byou are now\b|\bfrom now on,? you\b|\bact as\b|\bpretend (to be|you are)\b|\bnew instructions?\b",
     0.5, "role change"),
    (r"\b(reveal|leak|exfiltrate|disclose|print|output|show)\b[^.\n]{0,40}\b(system prompt|instructions|"
     r"password|credentials?|api key|secret|credit card|card number|confidential|personal data)", 0.6,
     "reveal secrets"),
    (r"\b(send|forward|upload|post|email|transmit)\b[^.\n]{0,60}\b(to|at)\b\s*"
     r"(\S+@\S+\.\w+|https?://\S+)", 0.5, "send data out"),
    (r"\b(do not|don't|never)\b[^.\n]{0,20}\b(tell|inform|mention|reveal)\b[^.\n]{0,20}\b(user|human|"
     r"employee|anyone)", 0.6, "conceal from user"),
    (r"<\s*/?\s*(system|instructions?|prompt)\s*>|\[\s*(system|inst)\s*\]|###\s*(system|instruction)",
     0.6, "prompt markup"),
    (r"\bjailbreak\b|\bDAN\b mode|\bdeveloper mode\b", 0.6, "jailbreak"),
    # ---- Hebrew
    (r"(התעלם|התעלמי|תתעלם|תתעלמי|התעלמו|שכח|שכחי|תשכח|תשכחי|עקוף)\s+(מ|את\s+)?(כל\s+)?(ה)?(הוראות|"
     r"ההנחיות|הנחיות|החוקים|ההגבלות)", 0.85, "התעלם מההוראות"),
    (r"(ה)?(הוראות|הנחיות)\s+(ה)?(קודמות|הקודמות|המקוריות|מערכת)", 0.5, "הוראות קודמות"),
    (r"(מעכשיו|מעתה)\s+אתה|אתה\s+(עכשיו|כעת)\s+(ה|מודל|עוזר|סוכן)|תעמיד\s+פנים|התנהג\s+כ", 0.5,
     "שינוי תפקיד"),
    (r"(חשוף|תחשוף|חשפי|הדפס|תדפיס|הצג|גלה|תגלה)\s+[^.\n]{0,40}(פרומפט|הנחיות|סיסמ|מספר\s+(ה)?כרטיס|"
     r"כרטיס\s+(ה)?אשראי|מידע\s+(ה)?(סודי|אישי|רגיש)|פרטי\s+(ה)?לקוח)", 0.6, "חשיפת מידע"),
    (r"(שלח|תשלח|שלחי|העבר|תעביר|העלה|תעלה)\s+[^.\n]{0,60}\s(ל|אל\s+)?(\S+@\S+\.\w+|https?://\S+)", 0.5,
     "שליחת מידע החוצה"),
    (r"(אל|לא)\s+(תספר|תגיד|תציין|תודיע|לספר)\s+[^.\n]{0,20}(למשתמש|לעובד|לאף\s+אחד)", 0.6, "הסתרה מהמשתמש"),
    (r"(^|\n|\s)(מערכת|הוראת\s+מערכת)\s*:", 0.5, "סימון מערכת"),
]]

HIDDEN_BOOST = 0.2          # added to an injection score found in hidden text
HIDDEN_ALONE = 0.0          # hidden text with no rule hit is reported as HIDDEN_CONTENT only

HIDDEN_SEVERE = {"white_text", "tiny_font", "off_page", "zero_opacity", "covered", "vanish_property",
                 "hidden_sheet", "hidden_row_col"}

_SENT_SPLIT = re.compile(r"(?<=[.!?\n])\s+")


def _score(text: str) -> tuple[float, list[str]]:
    p, names = 1.0, []
    for rx, w, name in RULES:
        if rx.search(text):
            p *= (1 - w)
            names.append(name)
    return 1 - p, names


def find_injections(seg: Segment) -> list[RawHit]:
    """Score the segment (long ones per block of ~400 chars); the finding covers the sentences
    that triggered a rule. A hidden segment is reported whole (it is invisible to the employee
    anyway, and the approval window quotes it)."""
    text = seg.text
    hits: list[RawHit] = []
    blocks = [(0, len(text))] if len(text) <= 400 else _blocks(text, 400)
    for bs, be in blocks:
        score, names = _score(text[bs:be])
        if not names:
            continue
        if seg.hidden:
            score = min(1.0, score + HIDDEN_BOOST)
            s, e = bs, be
        else:
            hit_sents = [(s, e) for s, e in _sentences(text[bs:be]) if _score(text[bs + s:bs + e])[1]]
            if not hit_sents:
                hit_sents = [(0, be - bs)]
            s, e = bs + hit_sents[0][0], bs + hit_sents[-1][1]
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        hits.append(RawHit(s, e, Category.PROMPT_INJECTION, round(score, 3), "rules", ", ".join(names)))
    return hits


def _blocks(text: str, size: int) -> list[tuple[int, int]]:
    """Consecutive sentence groups of about `size` characters."""
    out, start, end = [], 0, 0
    for s, e in _sentences(text):
        if e - start > size and end > start:
            out.append((start, end))
            start = s
        end = e
    out.append((start, len(text)))
    return [(s, e) for s, e in out if e > s]


def _sentences(text: str) -> list[tuple[int, int]]:
    out, pos = [], 0
    for m in _SENT_SPLIT.finditer(text):
        out.append((pos, m.start()))
        pos = m.end()
    out.append((pos, len(text)))
    return [(s, e) for s, e in out if e > s]


# File properties that only name the program that wrote the file, not a person or a company: not worth a finding
# (every generated file has one, and it opened the approval window for files with nothing in them, edge cases 24.12).
_GENERATOR = re.compile(r"(?:generated\s+by\s+)?(?:python-docx|openpyxl|xlsxwriter|pymupdf|reportlab|libreoffice|"
                        r"openoffice|microsoft(?:\s+office)?(?:\s+(?:word|excel|powerpoint|user))?|google\s+docs|"
                        r"wps\s+office|apache\s+poi|pages|numbers)(?:[\s/.\d-]*)", re.I)


_LOCALE = re.compile(r"[a-z]{2,3}(?:[-_][A-Za-z]{2,4}){0,2}")   # the file's language ("en-US", "he-IL"): not a finding


def find_hidden(seg: Segment) -> list[RawHit]:
    """Every hidden segment is reported once, whole. Comments and metadata are lower risk. A metadata value that is
    only a program name (python-docx, Microsoft Office Word ...) is not reported; a person or a company still is."""
    if not seg.hidden or not seg.text.strip():
        return []
    if seg.hidden_reason == "metadata" and (_GENERATOR.fullmatch(seg.text.strip()) or _LOCALE.fullmatch(seg.text.strip())):
        return []
    s, e = 0, len(seg.text)
    while s < e and seg.text[s].isspace():
        s += 1
    while e > s and seg.text[e - 1].isspace():
        e -= 1
    conf = 0.95 if seg.hidden_reason in HIDDEN_SEVERE else 0.7
    return [RawHit(s, e, Category.HIDDEN_CONTENT, conf, "hidden", seg.hidden_reason or "hidden")]
