"""python make_examples.py -> examples/*.json (valid against the contracts)."""
import json
from datetime import datetime, timezone
from pathlib import Path
from agentguard_contracts import *

out = Path(__file__).parent / "examples"; out.mkdir(exist_ok=True)
now = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
cats = {c: CategoryRule(action=Action.PSEUDONYMIZE) for c in Category}
cats[Category.NATIONAL_ID] = CategoryRule(action=Action.PSEUDONYMIZE, min_confidence=0.9)
cats[Category.CREDIT_CARD] = CategoryRule(action=Action.REDACT, min_confidence=0.9)
cats[Category.AMOUNT] = CategoryRule(action=Action.GENERALIZE)
cats[Category.DATE] = CategoryRule(action=Action.WARN)
cats[Category.PROMPT_INJECTION] = CategoryRule(action=Action.STRIP, min_confidence=0.7)
cats[Category.HIDDEN_CONTENT] = CategoryRule(action=Action.STRIP, min_confidence=0.0)
policy = Policy(
    policy_version=1, org_name="C2 (demo)", categories=cats,
    dictionary=[DictionaryTerm(term="פרויקט מגדלי הים")],
    amount_buckets=[AmountBucket(up_to=100_000, label_he="עד 100 אלף ₪"),
                    AmountBucket(up_to=1_000_000, label_he="בין 100 אלף למיליון ₪"),
                    AmountBucket(up_to=5_000_000, label_he="בין 1 ל-5 מיליון ₪"),
                    AmountBucket(up_to=None, label_he="מעל 5 מיליון ₪")],
    sites=[SiteRule(app="chatgpt", host_patterns=["chatgpt.com", "chat.openai.com"]),
           SiteRule(app="claude", host_patterns=["claude.ai"]),
           SiteRule(app="gemini", host_patterns=["gemini.google.com"])],
    updated_at=now)
(out / "policy_default.json").write_text(policy.model_dump_json(indent=2), encoding="utf-8")

text = "שלום, מצורף כתב התביעה של ישראל ישראלי, ת\"ז 123456782."
seg = Segment(segment_id="text:0", file_id="text", text=text, location=Location(file_type="text"))
s = text.index("ישראל ישראלי"); e = s + len("ישראל ישראלי")
f = Finding(finding_id="f-1", segment_id="text:0", start=s, end=e, text=text[s:e], category="PERSON",
            confidence=0.93, severity="high", detector="ner", explanation_he="שם של אדם")
op = EditOp(op_id="op-1", finding_ids=["f-1"], segment_id="text:0", start=s, end=e,
            action="pseudonymize", replacement="PERSON_001", reversible=True)
plan = EditPlan(file_id="text", ops=[op])
scan = ScanResult(job_id="job-1", needs_review=True, items=[ItemReview(item_id="text", display_name="הודעה",
        file_type="text", coverage=Coverage(status="full"), findings=[f], plan=plan, severity="high")])
for name, obj in {"segment_text": seg, "finding": f, "edit_plan": plan, "scan_result": scan,
                  "worker_decision_batch": WorkerDecision(job_id="job-1", action="approve", decided_at=now),
                  "event_remediated": MetadataEvent(event_id="e-1", event_type="risk_remediated", device_id="d-1",
                      employee_id="emp-7", app="chatgpt", channel="web", event_time=now, item_kind="text",
                      risk_categories=["PERSON", "NATIONAL_ID"], risk_level="high", warning_displayed=True,
                      employee_response="approved", message_sent=True, risk_still_present=False,
                      coverage_status="full", agent_version="0.1.0", policy_version=1)}.items():
    (out / f"{name}.json").write_text(obj.model_dump_json(indent=2), encoding="utf-8")
batch = EventBatch([MetadataEvent.model_validate_json((out / "event_remediated.json").read_text(encoding="utf-8"))])
(out / "event_batch.json").write_text(batch.model_dump_json(indent=2), encoding="utf-8")
(out / "event_batch_response.json").write_text(EventBatchResponse(accepted=1, duplicates=0).model_dump_json(indent=2), encoding="utf-8")
print("examples:", sorted(p.name for p in out.glob("*.json")))
