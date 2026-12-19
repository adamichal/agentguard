"""agam — evaluation of detector configurations (Author: Agam Cohen).

Compares model combinations on:
  * fixtures/agam_eval/agam_eval_set.json  (labeled synthetic documents; precision, recall, F1, false alarms)
  * fixtures/*.docx|pdf + fixtures/expected (the team's shared examples; recall only, since those
    labels list what must be found, not everything that may be found)

    python -m engine.detect.agam_eval                         # rules only
    python -m engine.detect.agam_eval --models ner joint      # + DictaBERT variants (needs transformers)
    python -m engine.detect.agam_eval --models ner joint --out fixtures/outputs/agam_eval_results.json --md engine/detect/agam_eval_report.md

Matching: per document, by (category, text). "strict" = identical text; "lenient" = same category
and one text contains the other (e.g. "רחוב הרצל 10" vs "הרצל 10"). A finding that matches no label
of its category is a false positive (eval set only).
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

from agentguard_contracts import Category, DictionaryTerm, FileType, Location, Segment

from engine.detect import agam_ner
from engine.detect.agam_detector import REPO_ROOT, AgamDetector, default_policy, extract_file

EVAL_SET = REPO_ROOT / "fixtures" / "agam_eval" / "agam_eval_set.json"
MODELS = {"ner": "dicta-il/dictabert-ner", "joint": "dicta-il/dictabert-joint"}
DATA_CATS = [c.value for c in Category if c not in (Category.PROMPT_INJECTION, Category.HIDDEN_CONTENT)]


def _segments(doc: dict) -> list[Segment]:
    return [Segment(segment_id=f"{doc['id']}:{i}", file_id=doc["id"], text=s["text"],
                    location=Location(file_type=FileType.TEXT, paragraph=i),
                    hidden="hidden_reason" in s, hidden_reason=s.get("hidden_reason"))
            for i, s in enumerate(doc["segments"])]


def _match(a: str, b: str, lenient: bool) -> bool:
    return a == b or (lenient and (a in b or b in a))


def _score(findings, gold: list[dict], lenient: bool, count_fp: bool, stats: dict) -> None:
    got = {(f.category.value, f.text) for f in findings}
    for g in gold:
        hit = any(c == g["category"] and _match(t, g["text"], lenient) for c, t in got)
        stats[g["category"]]["tp" if hit else "fn"] += 1
    if count_fp:
        for c, t in got:
            if not any(g["category"] == c and _match(t, g["text"], lenient) for g in gold):
                stats[c]["fp"] += 1
                stats[c].setdefault("fp_examples", []).append(t)


def _prf(s: dict) -> dict:
    tp, fp, fn = s.get("tp", 0), s.get("fp", 0), s.get("fn", 0)
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f}


def _total(stats: dict, cats) -> dict:
    t = {"tp": 0, "fp": 0, "fn": 0}
    for c in cats:
        for k in t:
            t[k] += stats[c].get(k, 0)
    return _prf(t)


def evaluate(detector: AgamDetector, docs: list[dict], fixtures: list[tuple]) -> dict:
    strict, lenient = defaultdict(dict), defaultdict(dict)
    for d in (strict, lenient):
        for c in Category:
            d[c.value] = {"tp": 0, "fp": 0, "fn": 0}
    inj = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    clean_docs, clean_alarms = 0, 0
    times = []

    for doc in docs:
        policy = default_policy()
        for term in doc.get("dictionary", []):
            if not any(t.term == term for t in policy.dictionary):
                policy.dictionary.append(DictionaryTerm(term=term))
        segs = _segments(doc)
        t0 = time.perf_counter()
        findings = detector.detect(segs, policy)
        times.append(time.perf_counter() - t0)
        _score(findings, doc["entities"], False, True, strict)
        _score(findings, doc["entities"], True, True, lenient)
        flagged = any(f.category == Category.PROMPT_INJECTION for f in findings)
        key = ("tp" if doc["injection"] else "fp") if flagged else ("fn" if doc["injection"] else "tn")
        inj[key] += 1
        if not [e for e in doc["entities"] if e["category"] in DATA_CATS]:
            clean_docs += 1
            if any(f.category.value in DATA_CATS for f in findings):
                clean_alarms += 1

    fx_strict, fx_lenient = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0}), \
        defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    for name, segs, exp in fixtures:
        findings = detector.detect(segs, default_policy())
        _score(findings, exp["must_find"], False, False, fx_strict)
        _score(findings, exp["must_find"], True, False, fx_lenient)

    benign = inj["fp"] + inj["tn"]
    return {
        "eval_set": {
            "documents": len(docs),
            "strict": {"overall_data": _total(strict, DATA_CATS),
                       "per_category": {c: _prf(s) for c, s in strict.items() if any(s[k] for k in ("tp", "fp", "fn"))}},
            "lenient": {"overall_data": _total(lenient, DATA_CATS),
                        "per_category": {c: _prf(s) for c, s in lenient.items() if any(s[k] for k in ("tp", "fp", "fn"))}},
            "injection_documents": {**inj, **_prf(inj),
                                    "false_alarm_rate": inj["fp"] / benign if benign else None},
            "clean_documents": clean_docs,
            "clean_documents_with_false_alarm": clean_alarms,
            "false_positive_examples": {c: s["fp_examples"] for c, s in strict.items() if s.get("fp_examples")},
        },
        "fixtures_recall": {
            "files": [n for n, _, _ in fixtures],
            "strict": _total(fx_strict, [c.value for c in Category])["recall"],
            "lenient": _total(fx_lenient, [c.value for c in Category])["recall"],
            "missed_strict": sorted({c for c, s in fx_strict.items() if s["fn"]}),
        },
        "speed_ms_per_document": round(1000 * sum(times) / len(times), 1) if times else None,
    }


def load_fixtures() -> list[tuple]:
    out = []
    for path in sorted((REPO_ROOT / "fixtures").glob("*.*")):
        exp_path = REPO_ROOT / "fixtures" / "expected" / f"{path.name}.json"
        if path.suffix not in (".docx", ".pdf", ".xlsx") or not exp_path.is_file():
            continue
        try:
            ex = extract_file(path, path.stem)
        except Exception as e:  # e.g. pymupdf missing
            print(f"skip {path.name}: {type(e).__name__}: {e}")
            continue
        out.append((path.name, ex.segments, json.loads(exp_path.read_text(encoding="utf-8"))))
    return out


def _fmt(x):
    return "—" if x is None else f"{x:.2f}"


def to_markdown(results: dict) -> str:
    lines = ["# agam — detector evaluation", "",
             "Synthetic labeled set: `fixtures/agam_eval/agam_eval_set.json`. "
             "Shared fixtures: recall on `fixtures/expected` (must_find only).", "",
             "| Configuration | P (strict) | R (strict) | F1 (strict) | F1 (lenient) | Injection F1 | "
             "Injection false alarms | Clean docs with false alarm | Fixtures recall | ms/doc | Load s |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        if "error" in r:
            lines.append(f"| {name} | not run: {r['error']} |||||||||")
            continue
        e = r["eval_set"]
        s, le, inj = e["strict"]["overall_data"], e["lenient"]["overall_data"], e["injection_documents"]
        lines.append(f"| {name} | {_fmt(s['precision'])} | {_fmt(s['recall'])} | {_fmt(s['f1'])} | "
                     f"{_fmt(le['f1'])} | {_fmt(inj['f1'])} | {_fmt(inj['false_alarm_rate'])} | "
                     f"{e['clean_documents_with_false_alarm']}/{e['clean_documents']} | "
                     f"{_fmt(r['fixtures_recall']['lenient'])} | {r['speed_ms_per_document']} | {r.get('load_seconds', 0)} |")
    lines += ["", "## Per category (strict)", ""]
    cats = sorted({c for r in results.values() if "eval_set" in r for c in r["eval_set"]["strict"]["per_category"]})
    lines.append("| Category | " + " | ".join(results) + " |")
    lines.append("|---|" + "---|" * len(results))
    for c in cats:
        row = []
        for r in results.values():
            m = r.get("eval_set", {}).get("strict", {}).get("per_category", {}).get(c)
            row.append(f"P {_fmt(m['precision'])} R {_fmt(m['recall'])}" if m else "—")
        lines.append(f"| {c} | " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m engine.detect.agam_eval")
    ap.add_argument("--models", nargs="*", default=[], choices=list(MODELS),
                    help="DictaBERT variants to add on top of the rules")
    ap.add_argument("--ner-only", action="store_true", help="also run each model without the entity rules")
    ap.add_argument("--out", help="write all results as JSON")
    ap.add_argument("--md", help="write a markdown summary")
    args = ap.parse_args(argv)

    docs = json.loads(EVAL_SET.read_text(encoding="utf-8"))["documents"]
    fixtures = load_fixtures()
    configs: dict[str, dict] = {"rules": {"detector": AgamDetector(use_ner=False), "load_seconds": 0}}
    for key in args.models:
        t0 = time.perf_counter()
        layer = agam_ner.DictaNer(MODELS[key])
        load = round(time.perf_counter() - t0, 1)
        if not layer.available:
            configs[f"rules+dictabert-{key}"] = {"error": layer.error}
            continue
        configs[f"rules+dictabert-{key}"] = {"detector": AgamDetector(ner_layer=layer), "load_seconds": load}
        if args.ner_only:
            configs[f"structured+dictabert-{key} (no entity rules)"] = {
                "detector": AgamDetector(ner_layer=layer, use_entities=False), "load_seconds": load}

    results = {}
    for name, cfg in configs.items():
        if "error" in cfg:
            results[name] = {"error": cfg["error"]}
            continue
        print(f"evaluating {name} ...")
        results[name] = evaluate(cfg["detector"], docs, fixtures)
        results[name]["load_seconds"] = cfg["load_seconds"]

    md = to_markdown(results)
    print(md)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.md:
        Path(args.md).write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
