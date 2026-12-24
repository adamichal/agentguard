import re
import pytest
from agentguard_contracts import TOKEN_REGEX, Category


def test_same_value_same_token_and_spelling_variants(vault):
    t1 = vault.pseudonym("ישראל ישראלי", Category.PERSON, "s")
    assert t1 == "PERSON_001"
    assert vault.pseudonym("  ישראל   ישראלי ", Category.PERSON, "s") == t1
    assert vault.pseudonym("דנה לוי", Category.PERSON, "s") == "PERSON_002"
    assert vault.pseudonym("050-1234567", Category.PHONE, "s") == vault.pseudonym("0501234567", Category.PHONE, "s")
    assert vault.pseudonym("Dana@Alpha.co.il", Category.EMAIL, "s") == vault.pseudonym("dana@alpha.co.il", Category.EMAIL, "s")


def test_every_token_matches_the_contract_regex(vault):
    for i, cat in enumerate(["PERSON", "ORG", "LOCATION", "PROJECT", "NATIONAL_ID", "CREDIT_CARD",
                             "IBAN", "BANK_ACCOUNT", "PHONE", "EMAIL", "ORG_TERM"]):
        tok = vault.pseudonym(f"value {i} 1234", Category(cat), "s")
        assert re.fullmatch(TOKEN_REGEX, tok), tok


@pytest.mark.parametrize("cat", ["AMOUNT", "DATE", "PROMPT_INJECTION", "HIDDEN_CONTENT"])
def test_non_reversible_categories_are_refused(vault, cat):
    with pytest.raises(ValueError):
        vault.pseudonym("x", Category(cat), "s")


def test_scopes_are_separate(vault):
    a = vault.pseudonym("ישראל ישראלי", Category.PERSON, "A")
    vault.pseudonym("משה כהן", Category.PERSON, "B")
    assert vault.restore(f"שלום {a}", "B").text == "שלום משה כהן"  # same token, other person in B
    assert vault.restore(f"שלום {a}", "C").unknown_tokens == [a]


def test_restore_with_hebrew_prefixes_and_punctuation(vault):
    p = vault.pseudonym("ישראל ישראלי", Category.PERSON, "s")
    o = vault.pseudonym("אלפא נדל\"ן", Category.ORG, "s")
    r = vault.restore(f"שלחתי ל{p} ו{o}. **{p}**: מאשר. ({o})", "s")
    assert r.text == "שלחתי לישראל ישראלי ואלפא נדל\"ן. **ישראל ישראלי**: מאשר. (אלפא נדל\"ן)"
    assert r.replaced == 4 and r.unknown_tokens == []


def test_restore_does_not_eat_longer_numbers_or_other_words(vault):
    vault.pseudonym("ישראל ישראלי", Category.PERSON, "s")
    r = vault.restore("PERSON_0012 XPERSON_001 PERSON_007", "s")
    assert r.replaced == 0
    assert r.unknown_tokens == ["PERSON_0012", "PERSON_007"]


def test_quote_variants_share_a_token(vault):
    assert vault.pseudonym('אלפא נדל"ן', Category.ORG, "s") == vault.pseudonym("אלפא נדל״ן", Category.ORG, "s")


def test_restore_api_returns_plain_dict_for_pywebview(vault):
    from engine.vault import RestoreApi
    tok = vault.pseudonym("ישראל ישראלי", Category.PERSON, "dev")
    out = RestoreApi(vault, "dev").restore(f"שלום ל{tok}, ו-PERSON_999")
    assert out == {"text": "שלום לישראל ישראלי, ו-PERSON_999", "replaced": 1, "unknown_tokens": ["PERSON_999"]}


def test_restore_accepts_a_space_or_a_hyphen_instead_of_the_underscore(vault):
    vault.pseudonym("ישראל ישראלי", Category.PERSON, "s")
    r = vault.restore("PERSON 001, Person-001 ול-PERSON 001.", "s")
    assert r.text == "ישראל ישראלי, ישראל ישראלי ול-ישראל ישראלי." and r.replaced == 3
    r = vault.restore("ID 123456 and PHONE-12", "s")                     # not tokens of this vault / too short
    assert r.text == "ID 123456 and PHONE-12" and r.replaced == 0


def test_restore_accepts_escaped_and_lower_case_tokens(vault):
    vault.pseudonym("ישראל ישראלי", Category.PERSON, "s")
    vault.pseudonym("123456782", Category.NATIONAL_ID, "s")
    r = vault.restore(r"PERSON\_001, person_001, Person_001, _PERSON_001_", "s")
    assert r.text == "ישראל ישראלי, ישראל ישראלי, ישראל ישראלי, _ישראל ישראלי_" and r.replaced == 4
    r = vault.restore(r"user_id_001 person_999 PERSON\_998", "s")      # code; ordinary text; ours but unknown
    assert r.text == r"user_id_001 person_999 PERSON\_998" and r.unknown_tokens == ["PERSON_998"]
