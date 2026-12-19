"""agam — writes the real outputs of Agam's modules to fixtures/outputs for the team (Author: Agam Cohen).

    python engine/plan/agam_tests/agam_make_outputs.py

For every fixture (docx, pdf when pymupdf is installed, xlsx) with fixtures/expected/<name>.json:
  fixtures/outputs/agam_<name>.findings.json   detector output (list of Finding)
  fixtures/outputs/agam_<name>.plan.json       {findings, plan, apply result} from the whole engine
  fixtures/outputs/agam_<name>.clean.<ext>     the clean copy (InMemoryVault, scope "job:fixtures")
plus fixtures/outputs/agam_demo_text.json: demo scenario 1 (typed message -> clean text -> restored).
Rules only (no DictaBERT), so the outputs are the same on every machine.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
for p in (ROOT, ROOT / "contracts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from engine.detect.agam_detector import AgamDetector  # noqa: E402
from engine.plan.agam_planner import protect_file, protect_text  # noqa: E402
from engine.vault import InMemoryVault  # noqa: E402

OUT = ROOT / "fixtures" / "outputs"
DEMO = ("שלום, מצרפת פרטים לבדיקה: הלקוח ישראל ישראלי, ת\"ז 123456782, מחברת אלפא נדל\"ן בע\"מ, "
        "חייב לנו 1,250,000 ₪. הטלפון שלו 050-1234567. מה לדעתך הסיכוי שנזכה בתביעה?")


def dump(obj):
    if isinstance(obj, list):
        return [dump(x) for x in obj]
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return obj


def write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote", path.relative_to(ROOT))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    det = AgamDetector(use_ner=False)
    has_pdf = importlib.util.find_spec("pymupdf") is not None
    for src in sorted((ROOT / "fixtures").iterdir()):
        if src.suffix not in (".docx", ".xlsx", ".pdf") or not (ROOT / "fixtures" / "expected" / f"{src.name}.json").is_file():
            continue
        if src.suffix == ".pdf" and not has_pdf:
            print("skip", src.name, "(pymupdf not installed)")
            continue
        tag = src.name if src.name.startswith("agam_") else f"agam_{src.name}"
        clean = OUT / f"{Path(tag).stem}.clean{src.suffix}"
        r = protect_file(src, clean, vault=InMemoryVault(), scope_id="job:fixtures", detector=det)
        write(OUT / f"{tag}.findings.json", dump(r["findings"]))
        write(OUT / f"{tag}.plan.json", {"file": src.name, "coverage": r["coverage"],
                                                  "findings": dump(r["findings"]), "plan": dump(r["plan"]),
                                                  "result": {**dump(r["result"]), "output_path": clean.name}})
    vault = InMemoryVault()
    r = protect_text(DEMO, vault=vault, scope_id="job:demo", detector=det)
    write(OUT / "agam_demo_text.json", {
        "scenario": "demo 1: typed message with an ID, a customer name and an amount",
        "input": DEMO, "findings": dump(r["findings"]), "plan": dump(r["plan"]),
        "output_text": r["result"].output_text, "residue_check_passed": r["result"].residue_check_passed,
        "restored": vault.restore(r["result"].output_text, "job:demo").text})


if __name__ == "__main__":
    main()
