"""python export_schemas.py -> schemas/*.json (for the extension, server and console)."""
import json
from pathlib import Path
from agentguard_contracts import models, nm, server_api

out = Path(__file__).parent / "schemas"
out.mkdir(exist_ok=True)
names = ["Segment", "ExtractResult", "Finding", "EditPlan", "ApplyResult", "Job",
         "ScanResult", "WorkerDecision", "JobResult", "Policy", "MetadataEvent"]
for n in names:
    (out / f"{n}.json").write_text(json.dumps(getattr(models, n).model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8")
for n in ["Hello", "ScanText", "ScanFilesBegin", "FileChunk", "Cancel", "RestoreText",
          "HelloAck", "Progress", "Verdict", "Restored", "Error"]:
    (out / f"nm_{n}.json").write_text(json.dumps(getattr(nm, n).model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8")
for n in ["EventBatch", "EventBatchResponse", "EnrollRequest", "EnrollResponse", "PolicyResponse"]:
    (out / f"{n}.json").write_text(json.dumps(getattr(server_api, n).model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8")
print("wrote", len(list(out.glob("*.json"))), "schemas")
