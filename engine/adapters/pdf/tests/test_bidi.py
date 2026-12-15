"""Visual -> logical order for Hebrew lines with numbers, e-mails and English inside."""
from engine.adapters.pdf import bidi


def logical(visual: str, base: str = "R") -> str:
    out = bidi.visual_to_logical(list(visual), lambda c: c, base)
    return "".join(bidi.mirror(c) if rtl else c for c, rtl in out)


def test_hebrew_with_number_keeps_the_number_left_to_right():
    # "הרצל 10 תל אביב" drawn right to left
    assert logical("ביבא לת 10 לצרה") == "הרצל 10 תל אביב"


def test_amount_with_shekel_sign_and_colon():
    assert logical("₪ 1,250,000 :העיבתה םוכס") == "סכום התביעה: 1,250,000 ₪"


def test_email_inside_hebrew():
    assert logical("dana.levi@alpha-law.co.il :םיטרפל") == "לפרטים: dana.levi@alpha-law.co.il"


def test_brackets_are_mirrored_in_rtl_runs():
    assert logical("(רכושה :ןלהל)") == "(להלן: השוכר)"


def test_ltr_line_with_a_hebrew_word():
    assert logical("Tenant לארשי signed", base="L") == "Tenant ישראל signed"


def test_base_direction_is_the_first_strong_character():
    assert bidi.base_direction(" 123 שלום abc") == "R"
    assert bidi.base_direction("abc שלום") == "L"
    assert bidi.base_direction("123") == "L"
