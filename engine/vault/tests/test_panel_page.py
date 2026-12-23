"""The panel's own script, run in Node with a minimal page: which API does it use, and when?"""
import json
import re
import shutil
import subprocess

import pytest

from engine.vault.panel import PANEL_HTML

NODE = shutil.which("node")

PAGE = """
const els = {}, listeners = {}, timers = [];
const el = () => ({ style: {}, disabled: false, value: "", textContent: "", on: {},
                    addEventListener(t, f) { this.on[t] = f; } });
global.document = { getElementById: (id) => els[id] || (els[id] = el()) };
global.window = { location: { search: SEARCH }, addEventListener: (t, f) => { listeners[t] = f; } };
global.setTimeout = (f) => { timers.push(f); };
document.getElementById("restore").disabled = true;            // as in the HTML
const state = () => ({ mock: els.mock?.style.display === "block", enabled: !document.getElementById("restore").disabled,
                       status: document.getElementById("status").textContent });
const connect = () => {
  window.pywebview = { api: { restore: async () => ({ text: "REAL", replaced: 1, unknown_tokens: [] }) } };
  listeners.pywebviewready();
};
const click = async () => { document.getElementById("input").value = "PERSON_001"; els.restore.on.click();
                            await new Promise((r) => setImmediate(r)); return document.getElementById("output").textContent; };
"""


def run_panel(steps: str, search: str = ""):
    if NODE is None:
        pytest.skip("needs Node.js")
    script = re.search(r"<script>(.*?)</script>", PANEL_HTML.read_text(encoding="utf-8"), re.S).group(1)
    page = PAGE.replace("SEARCH", json.dumps(search))
    # a script file on stdin: no command-line length or encoding limits on Windows
    code = f"{page}\n{script}\n(async () => {{ const out = []; {steps}; console.log(JSON.stringify(out)); }})();"
    r = subprocess.run([NODE, "-"], input=code.encode("utf-8"), capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return json.loads(r.stdout.decode("utf-8"))


def test_slow_vault_never_turns_into_the_mock():
    """The bug of 23.12: pywebview connected after 300 ms and the real window said 'mock'."""
    waiting, late, connected, text = run_panel(
        "out.push(state()); timers.forEach((f) => f()); out.push(state());"
        "connect(); out.push(state()); out.push(await click())")
    assert not waiting["mock"] and not waiting["enabled"]
    assert not late["mock"] and not late["enabled"] and "אין חיבור" in late["status"]
    assert connected == {"mock": False, "enabled": True, "status": ""}
    assert text == "REAL"


def test_mock_runs_only_when_asked_for():
    state, text = run_panel("out.push(state()); out.push(await click())", search="?mock")
    assert state["mock"] and state["enabled"] and text == "ישראל ישראלי"


def test_restore_button_starts_disabled():
    assert '<button id="restore" disabled>' in PANEL_HTML.read_text(encoding="utf-8")
