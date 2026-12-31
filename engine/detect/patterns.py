"""structured data detection: regex + checksum (Author: Agam Cohen).

Covers NATIONAL_ID, CREDIT_CARD, IBAN, BANK_ACCOUNT, PHONE, EMAIL.
Every hit is a RawHit; hybrid_detector turns hits into contract Findings.
Offsets are Python str indices (code points), as the contract requires.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from agentguard_contracts import Category


@dataclass
class RawHit:
    start: int
    end: int
    category: Category
    confidence: float
    detector: str          # one of the Finding.detector literals
    reason: str = ""       # short internal note (debugging / evaluation only)


# ------------------------------------------------------------------ checksums
def israeli_id_valid(digits: str) -> bool:
    """Israeli ID check digit (9 digits, shorter ones are left-padded with zeros)."""
    if not digits.isdigit() or not 5 <= len(digits) <= 9:
        return False
    digits = digits.zfill(9)
    if digits == "000000000":
        return False
    total = 0
    for i, c in enumerate(digits):
        x = int(c) * (1 + i % 2)
        total += x - 9 if x > 9 else x
    return total % 10 == 0


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) < 12:
        return False
    total = 0
    for i, c in enumerate(reversed(digits)):
        x = int(c)
        if i % 2:
            x *= 2
            if x > 9:
                x -= 9
        total += x
    return total % 10 == 0


IBAN_LENGTHS = {"IL": 23, "GB": 22, "DE": 22, "FR": 27, "ES": 24, "IT": 27, "NL": 18, "CH": 21,
                "AE": 23, "BE": 16, "AT": 20, "IE": 22, "PL": 28, "PT": 25, "SE": 24, "CY": 28,
                "GR": 27, "LU": 20, "DK": 18, "NO": 15, "FI": 18}


def iban_valid(iban: str) -> bool:
    iban = iban.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban):
        return False
    expected = IBAN_LENGTHS.get(iban[:2])
    if expected and len(iban) != expected:
        return False
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


# ------------------------------------------------------------------ context helpers
def _near(text: str, start: int, end: int, words: re.Pattern, window: int = 40) -> bool:
    return bool(words.search(text[max(0, start - window):start])
                or words.search(text[end:end + 15]))


# ID context, including company and dealer numbers (same 9 digits and check digit): ח.פ. / ח"פ / ע.מ. /
# עוסק מורשה / מספר חברה / company number. No separate category in the contracts: they are reported as NATIONAL_ID.
ID_CONTEXT = re.compile(r'ת(?:""?|״)ז|ת\.ז|תעודת\s+ה?זהות|מספר\s+ה?זהות|\bID\b|\bI\.D\b|identity'
                        r'|ח\.\s?פ|ח(?:""?|״)פ|ע\.\s?מ\.|ע(?:""?|״)מ|עוסק\s+מורשה|עוסק\s+פטור'
                        r'|(?:מספר|מס[\'׳.])\s*(?:חברה|עוסק|תאגיד)|company\s+(?:no|number|reg)|\bVAT\b', re.I)
CARD_CONTEXT = re.compile(r'כרטיס|אשראי|ויזה|מאסטרקארד|ישראכרט|אמריקן|דיינרס|credit|card|visa|'
                          r'mastercard|amex', re.I)
IBAN_CONTEXT = re.compile(r'IBAN|חשבון|account', re.I)
PHONE_CONTEXT = re.compile(r'טלפון|טל[\'׳]|נייד|פקס|phone|tel|mobile|fax', re.I)
BANK_CONTEXT = re.compile(r'חשבון|ח-ן|ח\.ן|ח"ן|ח״ן|account|acct', re.I)

# ------------------------------------------------------------------ patterns
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+])(?<![A-Za-z0-9]-)[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
IBAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30}(?![A-Za-z0-9])")
CARD_RE = re.compile(r"(?<!\d)(?<!\d-)(?:\d[ -]?){12,18}\d(?![\d-])")
# 9 digits as one run, as 8 + "-" + check digit, or in groups of 3 (123-456-782 / 123 456 782); never part of a
# longer digit run. Only the check digit decides whether it is an ID, not a word before it.
# The space/hyphen guards belong to the grouped form only: a plain 9-digit ID followed by " 050-..." or " 2026" is still
# an ID (review on #40). Grouped digits followed by a currency are an amount ("סכום 123 456 782 ₪"), not an ID.
ID_RE = re.compile(r"(?<!\d)(?<!\d-)(?:(?:\d{9}|\d{8}-\d|\d{5,8})(?![\d-])"
                   r"|(?<!\d )\d{3}([- ])\d{3}\1\d{3}(?!\d|[- ]\d)(?!\s*(?:₪|ש\"ח|ש״ח|שקל|NIS|ILS|\$|€|£)))")
# Israeli phones: mobile 05X, landline 02/03/04/08/09, 07X VOIP, 1-700/1-800, +972
PHONE_RE = re.compile(
    r"(?<![\d+])(?:"
    r"(?:\+|00)972[ .-]?\(?0?\)?(?:5\d|7\d|[23489])[ .-]?\d{3}[ .-]?\d{4}"
    r"|0(?:5\d|7\d)[ .-]?\d{3}[ .-]?\d{4}"
    r"|0[23489][ .-]?\d{3}[ .-]?\d{4}"
    r"|1-?(?:700|800|599)-?\d{3}-?\d{3}"
    r"|\+(?!972)\d{1,3}[ -]?(?:\(\d{1,4}\)[ -]?)?\d{2,4}[ -]?\d{3,4}[ -]?\d{3,4}"
    r")(?![\d])"
)
# "בנק 12 סניף 345 חשבון 123456" / "account no. 12-345-123456"
BANK_RE = re.compile(
    r"(?:(?:בנק|bank)\s*(?:מס['׳]?\s*)?\d{2}\s*,?\s*(?:סניף|branch)\s*(?:מס['׳]?\s*)?\d{3}\s*,?\s*)?"
    r"(?:מספר\s+)?(?:חשבון|ח-ן|ח\"ן|ח״ן|account|acct)(?:\s*(?:מס['׳]?|מספר|no\.?|number|#))?\s*:?\s*"
    r"(?P<num>\d{2,3}[-/]\d{3}[-/]\d{4,9}|\d{4,9})(?![\d])",
    re.I,
)


def find_structured(text: str) -> list[RawHit]:
    hits: list[RawHit] = []

    for m in EMAIL_RE.finditer(text):
        hits.append(RawHit(m.start(), m.end(), Category.EMAIL, 0.98, "regex", "email"))

    for m in IBAN_RE.finditer(text):
        raw = m.group(0)
        if iban_valid(raw):
            hits.append(RawHit(m.start(), m.end(), Category.IBAN, 0.98, "checksum", "iban mod97"))
        elif raw.startswith("IL") and len(raw.replace(" ", "")) == 23 and _near(text, m.start(), m.end(), IBAN_CONTEXT):
            hits.append(RawHit(m.start(), m.end(), Category.IBAN, 0.7, "regex", "iban shape + context"))

    taken = [(h.start, h.end) for h in hits]

    def free(s: int, e: int) -> bool:
        return all(e <= a or s >= b for a, b in taken)

    for m in CARD_RE.finditer(text):
        s, e = m.start(), m.end()
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw)
        if not 13 <= len(digits) <= 19 or not free(s, e):
            continue
        grouped = bool(re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}", raw))
        brand = bool(re.match(r"4|5[1-5]|2[2-7]|3[47]|6(?:011|5)|3(?:0[0-5]|[68])", digits))
        context = _near(text, s, e, CARD_CONTEXT)
        if luhn_valid(digits) and (brand or context):
            conf, det, why = (0.98 if context else 0.93), "checksum", "luhn"
        elif grouped and brand and context:
            # demo / mistyped numbers fail Luhn but are still clearly card numbers
            conf, det, why = 0.9, "regex", "card shape + brand + context"
        elif context and (grouped or brand):
            conf, det, why = 0.75, "regex", "card shape + context"
        else:
            continue
        hits.append(RawHit(s, e, Category.CREDIT_CARD, conf, det, why))
        taken.append((s, e))

    for m in PHONE_RE.finditer(text):
        s, e = m.start(), m.end()
        raw = m.group(0)
        # 9 bare digits that pass the ID check digit, with no phone word nearby, are an ID
        if raw.isdigit() and len(raw) == 9 and israeli_id_valid(raw) and not _near(text, s, e, PHONE_CONTEXT):
            continue
        if free(s, e):
            hits.append(RawHit(s, e, Category.PHONE, 0.9, "regex", "phone"))
            taken.append((s, e))

    for m in ID_RE.finditer(text):
        s, e = m.start(), m.end()
        if not free(s, e):
            continue
        digits = re.sub(r"[- ]", "", m.group(0))
        context = _near(text, s, e, ID_CONTEXT)
        if israeli_id_valid(digits):
            if len(digits) == 9:
                # 9 digits with a valid Israeli check digit are an ID (or a company number: same check digit), with or
                # without an "ID" word near them, so above the default threshold either way. A number whose check digit
                # is wrong stays unmasked even after "ת"ז": only what can really be an ID is masked.
                conf = 0.97 if context else 0.92
            elif context:
                conf = 0.9
            else:
                continue          # short number with a valid check digit is too common
            hits.append(RawHit(s, e, Category.NATIONAL_ID, conf, "checksum", "israeli id check digit"))
            taken.append((s, e))
        elif context and len(digits) == 9:
            hits.append(RawHit(s, e, Category.NATIONAL_ID, 0.6, "regex", "9 digits + id context"))
            taken.append((s, e))

    for m in BANK_RE.finditer(text):
        s, e = m.start("num"), m.end("num")
        if free(s, e):
            hits.append(RawHit(s, e, Category.BANK_ACCOUNT, 0.8, "regex", "account number + context"))
            taken.append((s, e))

    return hits
