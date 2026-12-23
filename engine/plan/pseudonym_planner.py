"""AgentGuard Planner (Author: Agam Cohen).

Implements agentguard_contracts.interfaces.Planner:

    PseudonymPlanner().plan(file_id, segments, findings, policy, vault, scope_id) -> EditPlan
    PseudonymPlanner().apply_text(text, plan) -> ApplyResult          # typed messages

and one command for the whole engine on a file (adapters + detector + planner + vault):

    python -m engine.plan.pseudonym_planner protect fixtures/lease_agreement.docx out/lease_clean.docx
    python -m engine.plan.pseudonym_planner protect-text "ת\"ז 123456782, דנה לוי, 12,500 ₪"

Rules (agreed with May and Michal, see README.md):
  * action per finding = policy.categories[category].action; a dictionary finding takes the action of
    its own term (DictionaryTerm.action), whatever its category's action is
      pseudonymize -> vault.pseudonym(value, category, scope_id)    reversible
      generalize   -> AMOUNT: the policy's amount bucket ("עד 100 אלף ₪"); DATE: month + year;
                      anything else: "[<category>]"                    not reversible
      redact       -> "[REDACTED]"                                     not reversible
      strip        -> ""                                               not reversible
      warn/ignore  -> no op (warn findings are still shown in the approval window)
  * HIDDEN_CONTENT never gets an op: EditPlan.strip_hidden removes hidden segments.
    Every finding inside a hidden segment (including PROMPT_INJECTION) gets no op either when
    strip_hidden is on: the whole segment goes.
  * a pseudonymize on a category the vault has no token for (AMOUNT, DATE) falls back to generalize.
  * ops never overlap (doccommon.ops rejects overlaps): findings whose spans overlap, nested or
    partially, become ONE op over the union of their spans, with the strongest action of the group
    and every finding id in it (ORG_TERM "פרויקט מגדלי הים" covers PROJECT "מגדלי הים"; a visible
    prompt injection (strip) covers what is inside it). No finding is dropped, so no tail of a
    partially overlapping finding is left in the text.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from agentguard_contracts import (Action, ApplyResult, Category, EditOp, EditPlan, Finding, Policy,
                                  Segment)

from engine.adapters.doccommon import ops as doc_ops

REDACTED = "[REDACTED]"
NO_OP_CATEGORIES = {Category.HIDDEN_CONTENT}
TOKEN_CATEGORIES = {Category.PERSON, Category.ORG, Category.LOCATION, Category.PROJECT,
                    Category.NATIONAL_ID, Category.CREDIT_CARD, Category.IBAN, Category.BANK_ACCOUNT,
                    Category.PHONE, Category.EMAIL, Category.ORG_TERM}
ACTION_RANK = {Action.STRIP: 4, Action.REDACT: 3, Action.PSEUDONYMIZE: 2, Action.GENERALIZE: 1}

MONTHS_HE = ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר",
             "אוקטובר", "נובמבר", "דצמבר"]
_MONTH_NAMES = {m: i + 1 for i, m in enumerate(MONTHS_HE)} | {"מרס": 3}
_MONTH_NAMES_EN = {m.lower(): i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"])}
_MONTH_NAMES_EN |= {k[:3]: v for k, v in _MONTH_NAMES_EN.items()} | {"sept": 9}

_CURRENCIES = [("₪", "₪"), ("ש\"ח", "₪"), ("ש״ח", "₪"), ("ש''ח", "₪"), ("שח", "₪"), ("שקל", "₪"),
               ("NIS", "₪"), ("ILS", "₪"), ("מלש\"ח", "₪"), ("אש\"ח", "₪"), ("$", "$"), ("USD", "$"),
               ("דולר", "$"), ("€", "€"), ("EUR", "€"), ("אירו", "€"), ("יורו", "€"), ("£", "£"),
               ("GBP", "£"), ("ליש\"ט", "£")]
_MAGNITUDES = [("מיליארד", 1e9), ("billion", 1e9), ("מיליוני", 1e6), ("מיליון", 1e6), ("מליון", 1e6),
               ("million", 1e6), ("מלש\"ח", 1e6), ("אלפים", 1e3), ("אלף", 1e3), ("thousand", 1e3),
               ("אש\"ח", 1e3)]


# ====================================================================== value helpers
def parse_amount(text: str) -> tuple[float | None, str]:
    """'1.2 מיליון ש"ח' -> (1200000.0, '₪'); '$48,500' -> (48500.0, '$')."""
    currency = "₪"
    for token, sym in _CURRENCIES:
        if token in text:
            currency = sym
            break
    m = re.search(r"\d{1,3}(?:[,\u202F\u00A0 ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", text)
    if not m:
        return None, currency
    value = float(re.sub(r"[,\u202F\u00A0 ]", "", m.group(0)))
    rest = text[m.end():]
    for word, mult in _MAGNITUDES:
        if word in rest or word in text[:m.start()]:
            value *= mult
            break
    else:
        if re.match(r"\s?[KkMB]\b", rest):
            value *= {"K": 1e3, "k": 1e3, "M": 1e6, "B": 1e9}[rest.strip()[0]]
    return value, currency


def _dictionary_term(f: Finding, policy: Policy):
    """The dictionary term a dictionary finding came from (English terms match in any case)."""
    text = f.text.strip()
    for t in policy.dictionary:
        term = t.term.strip()
        if term == text or (term.isascii() and term.casefold() == text.casefold()):
            return t
    return None


def amount_bucket(text: str, policy: Policy) -> str:
    value, currency = parse_amount(text)
    if value is None or not policy.amount_buckets:
        return "[סכום]"
    for bucket in policy.amount_buckets:
        if bucket.up_to is None or value <= bucket.up_to:
            label = bucket.label_he
            return label.replace("₪", currency) if currency != "₪" else label
    return "[סכום]"


def generalize_date(text: str) -> str:
    """'01/03/2026' -> 'מרץ 2026'; '3 במרץ 2026' -> 'מרץ 2026'; 'March 3, 2026' -> 'מרץ 2026'."""
    m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-]((?:19|20)\d{2})", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MONTHS_HE[int(m.group(2)) - 1]} {m.group(3)}"
    m = re.search(r"((?:19|20)\d{2})-(\d{2})-\d{2}", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MONTHS_HE[int(m.group(2)) - 1]} {m.group(1)}"
    year = re.search(r"(?:19|20)\d{2}", text)
    for name, num in _MONTH_NAMES.items():
        if name in text:
            return f"{MONTHS_HE[num - 1]} {year.group(0)}" if year else MONTHS_HE[num - 1]
    for name, num in _MONTH_NAMES_EN.items():
        if re.search(rf"\b{name}\b", text, re.I):
            return f"{MONTHS_HE[num - 1]} {year.group(0)}" if year else MONTHS_HE[num - 1]
    return year.group(0) if year else "[תאריך]"


# ====================================================================== planner
class PseudonymPlanner:
    """Planner protocol: plan(...) -> EditPlan, apply_text(text, plan) -> ApplyResult."""

    def plan(self, file_id: str, segments: list[Segment], findings: list[Finding], policy: Policy,
             vault, scope_id: str) -> EditPlan:
        strip_hidden = policy.strip_hidden_content
        by_id = {s.segment_id: s for s in segments}
        candidates: list[tuple[Finding, Action]] = []
        for f in findings:
            seg = by_id.get(f.segment_id)
            if seg is None or f.category in NO_OP_CATEGORIES:
                continue
            if seg.hidden and strip_hidden:
                continue                                   # the whole hidden segment is removed
            action = self._action(f, policy)
            if action is None:
                continue
            candidates.append((f, action))

        ops: list[EditOp] = []
        per_seg: dict[str, list[tuple[Finding, Action]]] = {}
        for f, a in candidates:
            per_seg.setdefault(f.segment_id, []).append((f, a))

        for seg_id in [s.segment_id for s in segments if s.segment_id in per_seg]:
            text = by_id[seg_id].text
            for start, end, (rep, action), members in self._clusters(per_seg[seg_id]):
                value = text[start:end]
                replacement, reversible, action = self._replacement(value, rep.category, action, policy,
                                                                    vault, scope_id)
                ids = [rep.finding_id] + [m.finding_id for m in members if m.finding_id != rep.finding_id]
                ops.append(EditOp(
                    op_id=f"op-{len(ops) + 1}", finding_ids=ids, segment_id=seg_id, start=start, end=end,
                    action=action, replacement=replacement, reversible=reversible, enabled=True))
        return EditPlan(file_id=file_id, ops=ops, strip_hidden=strip_hidden)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _action(f: Finding, policy: Policy) -> Action | None:
        term = _dictionary_term(f, policy) if f.detector == "dictionary" else None
        if term is not None:
            action = Action(term.action)       # the action set on the term in the console wins
        else:
            rule = policy.categories.get(f.category)
            if rule is None or not rule.enabled:
                return None
            action = Action(rule.action)
        if action in (Action.WARN, Action.IGNORE):
            return None
        if action == Action.PSEUDONYMIZE and f.category not in TOKEN_CATEGORIES:
            action = Action.GENERALIZE
        return action

    @staticmethod
    def _clusters(items: list[tuple[Finding, Action]]):
        """Group findings whose spans overlap (directly or through a chain) and give each group ONE
        op over the union of its spans, so nothing of a partially overlapping finding stays in the
        text. The op takes the strongest action in the group (strip > redact > pseudonymize >
        generalize); the representative finding is the longest one with that action, and its
        category decides the token / range. A group with one outer finding gives that finding's span.
        Yields (start, end, (representative, action), members)."""
        order = sorted(items, key=lambda fa: (fa[0].start, -fa[0].end))
        groups: list[list[tuple[Finding, Action]]] = []
        end = -1
        for f, a in order:
            if groups and f.start < end:
                groups[-1].append((f, a))
                end = max(end, f.end)
            else:
                groups.append([(f, a)])
                end = f.end
        out = []
        for g in groups:
            start, stop = min(f.start for f, _ in g), max(f.end for f, _ in g)
            action = max((a for _, a in g), key=lambda a: ACTION_RANK[a])
            rep = max((f for f, a in g if a == action), key=lambda f: (f.end - f.start, -f.start))
            out.append((start, stop, (rep, action), [f for f, _ in g]))
        return out

    @staticmethod
    def _replacement(value: str, category: Category, action: Action, policy: Policy, vault, scope_id: str):
        if action == Action.PSEUDONYMIZE:
            return vault.pseudonym(value, category, scope_id), True, action
        if action == Action.GENERALIZE:
            if category == Category.AMOUNT:
                return amount_bucket(value, policy), False, action
            if category == Category.DATE:
                return generalize_date(value), False, action
            return f"[{category.value}]", False, action
        if action == Action.REDACT:
            return REDACTED, False, action
        return "", False, Action.STRIP

    # ------------------------------------------------------------------ typed messages
    def apply_text(self, text: str, plan: EditPlan) -> ApplyResult:
        seg_id = plan.ops[0].segment_id if plan.ops else f"{plan.file_id}:0"
        from agentguard_contracts import FileType, Location  # noqa: PLC0415
        seg = Segment(segment_id=seg_id, file_id=plan.file_id, text=text,
                      location=Location(file_type=FileType.TEXT))
        foreign = [op.op_id for op in plan.ops if op.enabled and op.segment_id != seg_id]
        clean, check, _ = doc_ops.apply_to_segments([seg], plan)
        out = clean[0].text if clean else ""
        applied = [op.op_id for op in check.ok_ops]
        removed = {op.op_id: text[op.start:op.end] for op in check.ok_ops
                   if not doc_ops.is_published(text[op.start:op.end], check.ok_ops)}
        residues = doc_ops.find_residues(clean, removed) if clean else []
        failed = sorted(set(check.failed) | set(foreign))
        return ApplyResult(file_id=plan.file_id, output_text=out, applied_op_ids=applied,
                           failed_op_ids=failed, hidden_removed=0,
                           residue_check_passed=not residues and not failed, residues=residues)


# ====================================================================== one command (engine, step 1 of 22.12)
def _adapter_for(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from engine.adapters.docx import DocxAdapter  # noqa: PLC0415
        return DocxAdapter()
    if suffix == ".pdf":
        from engine.adapters.pdf import PdfAdapter  # noqa: PLC0415
        return PdfAdapter()
    if suffix == ".xlsx":
        from engine.adapters.xlsx.adapter import XlsxAdapter  # noqa: PLC0415
        return XlsxAdapter()
    raise ValueError(f"no adapter for {suffix}")


def protect_file(path, out_path, policy: Policy | None = None, vault=None, scope_id: str = "job:cli",
                 detector=None) -> dict:
    """extract -> detect -> plan -> apply (+ residue check). Returns a summary dict."""
    from engine.detect.hybrid_detector import HybridDetector, default_policy  # noqa: PLC0415
    from engine.vault import InMemoryVault  # noqa: PLC0415
    path, out_path = Path(path), Path(out_path)
    policy = policy or default_policy()
    vault = vault or InMemoryVault()
    adapter = _adapter_for(path)
    ex = adapter.extract(path, "f1")
    if ex.error:
        return {"file": path.name, "error": ex.error.model_dump()}
    findings = (detector or HybridDetector()).detect(ex.segments, policy)
    plan = PseudonymPlanner().plan("f1", ex.segments, findings, policy, vault, scope_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    res = adapter.apply(path, ex, plan, out_path)
    return {"file": path.name, "coverage": ex.coverage.status, "findings": findings, "plan": plan,
            "result": res}


def protect_text(text: str, policy: Policy | None = None, vault=None, scope_id: str = "job:cli",
                 detector=None) -> dict:
    from engine.detect.hybrid_detector import HybridDetector, default_policy, text_segments  # noqa: PLC0415
    from engine.vault import InMemoryVault  # noqa: PLC0415
    policy = policy or default_policy()
    vault = vault or InMemoryVault()
    segs = text_segments(text)
    findings = (detector or HybridDetector()).detect(segs, policy)
    planner = PseudonymPlanner()
    plan = planner.plan("text", segs, findings, policy, vault, scope_id)
    return {"findings": findings, "plan": plan, "result": planner.apply_text(text, plan), "vault": vault}


def _dump(obj) -> object:
    if isinstance(obj, list):
        return [_dump(x) for x in obj]
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {k: _dump(v) for k, v in obj.items() if k != "vault"}
    return obj


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m engine.plan.pseudonym_planner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("protect", help="file in -> clean copy out")
    p1.add_argument("file")
    p1.add_argument("out")
    p1.add_argument("--json", help="write findings + plan + result here")
    p2 = sub.add_parser("protect-text", help="typed message in -> clean text out")
    p2.add_argument("text")
    for p in (p1, p2):
        p.add_argument("--policy", help="Policy JSON (default: contracts/examples/policy_default.json)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    policy = Policy.model_validate_json(Path(args.policy).read_text(encoding="utf-8")) if args.policy else None
    if args.cmd == "protect-text":
        r = protect_text(args.text, policy)
        print(r["result"].output_text)
        restored = r["vault"].restore(r["result"].output_text, "job:cli").text
        print(f"-- {len(r['findings'])} findings, {len(r['plan'].ops)} ops, residue check: "
              f"{'passed' if r['result'].residue_check_passed else 'FAILED'}; restored: {restored}")
        return 0
    r = protect_file(args.file, args.out, policy)
    if "error" in r:
        print(json.dumps(r, ensure_ascii=False))
        return 1
    res = r["result"]
    print(f"{r['file']}: coverage {r['coverage']}, {len(r['findings'])} findings, {len(r['plan'].ops)} ops, "
          f"applied {len(res.applied_op_ids)}, failed {len(res.failed_op_ids)}, hidden removed "
          f"{res.hidden_removed}, residue check {'passed' if res.residue_check_passed else 'FAILED'} -> {args.out}")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(_dump({k: v for k, v in r.items()}), ensure_ascii=False,
                                              indent=2) + "\n", encoding="utf-8")
    return 0 if res.residue_check_passed else 2


if __name__ == "__main__":
    raise SystemExit(_main())


__all__ = ["PseudonymPlanner", "amount_bucket", "generalize_date", "parse_amount", "protect_file", "protect_text"]
