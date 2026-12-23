"""What only the encrypted vault promises: persistence, nothing in the clear, keys, retention."""
import multiprocessing as mp
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from agentguard_contracts import Category
from engine.vault import (DEVICE_SCOPE, EncryptedVault, PlainFileKeyStore, RestoreApi, VaultCorruptError,
                          VaultKeyError)

NAME, ID = "ישראל ישראלי", "123456782"


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "vault.db", PlainFileKeyStore(tmp_path / "vault.key")


def open_vault(paths):
    return EncryptedVault(paths[0], paths[1])


def test_tokens_survive_a_restart(paths):
    with open_vault(paths) as v:
        t = v.pseudonym(NAME, Category.PERSON, DEVICE_SCOPE)
    with open_vault(paths) as v:
        assert v.pseudonym(NAME, Category.PERSON, DEVICE_SCOPE) == t
        assert v.pseudonym("דנה לוי", Category.PERSON, DEVICE_SCOPE) == "PERSON_002"   # counter kept too
        assert v.restore(f"שלום ל{t}", DEVICE_SCOPE).text == f"שלום ל{NAME}"


def test_no_original_value_on_disk(paths):
    with open_vault(paths) as v:
        v.pseudonym(NAME, Category.PERSON, "s")
        v.pseudonym(ID, Category.NATIONAL_ID, "s")
        v.pseudonym("dana@alpha.co.il", Category.EMAIL, "s")
    raw = b"".join(p.read_bytes() for p in paths[0].parent.glob("vault.db*"))
    for secret in (NAME, ID, "dana@alpha.co.il", "ישראל"):
        assert secret.encode("utf-8") not in raw
    assert b"PERSON_001" in raw                     # tokens are fake on purpose and stay readable


def test_wrong_key_is_refused_on_open(paths, tmp_path):
    open_vault(paths).close()
    with pytest.raises(VaultKeyError):
        EncryptedVault(paths[0], PlainFileKeyStore(tmp_path / "other.key"))


def test_a_value_moved_to_another_token_does_not_decrypt(paths):
    with open_vault(paths) as v:
        v.pseudonym(NAME, Category.PERSON, "s")
        v.pseudonym("דנה לוי", Category.PERSON, "s")
    db = sqlite3.connect(paths[0])
    row = db.execute("SELECT nonce, value FROM mapping WHERE token = 'PERSON_002'").fetchone()
    db.execute("UPDATE mapping SET nonce = ?, value = ? WHERE token = 'PERSON_001'", row)
    db.commit(); db.close()
    with open_vault(paths) as v, pytest.raises(VaultCorruptError):
        v.restore("PERSON_001", "s")


def test_two_processes_on_one_file_never_share_a_number(paths):
    a, b = open_vault(paths), open_vault(paths)
    try:
        tokens = []
        def work(v, prefix):
            for i in range(25):
                tokens.append(v.pseudonym(f"{prefix} {i}", Category.PERSON, "s"))
        ts = [threading.Thread(target=work, args=(a, "a")), threading.Thread(target=work, args=(b, "b"))]
        [t.start() for t in ts]; [t.join() for t in ts]
        assert len(set(tokens)) == 50
        assert a.pseudonym("b 3", Category.PERSON, "s") == b.pseudonym("b 3", Category.PERSON, "s")
    finally:
        a.close(); b.close()


def test_restore_auto_picks_the_job_that_knows_the_text(paths):
    with open_vault(paths) as v:
        p1 = v.pseudonym(NAME, Category.PERSON, "job-1")
        v.pseudonym(ID, Category.NATIONAL_ID, "job-1")
        time.sleep(0.01)
        p2 = v.pseudonym("משה כהן", Category.PERSON, "job-2")          # newer job, same token text
        assert p1 == p2 == "PERSON_001"
        res, scope = v.restore_auto("PERSON_001 ו-ID_001")             # only job-1 knows both
        assert scope == "job-1" and res.text == f"{NAME} ו-{ID}"
        res, scope = v.restore_auto("PERSON_001 בלבד")                  # both know it: newest wins
        assert scope == "job-2" and res.text == "משה כהן בלבד"
        res, scope = v.restore_auto("אין כאן טוקנים")
        assert scope is None and res.replaced == 0
        assert RestoreApi(v, None).restore("PERSON_001 ו-ID_001")["text"] == f"{NAME} ו-{ID}"


def test_delete_scope_and_purge(paths):
    with open_vault(paths) as v:
        v.pseudonym(NAME, Category.PERSON, "job-1")
        v.pseudonym(NAME, Category.PERSON, "job-2")
        assert v.delete_scope("job-1") == 1
        assert v.restore("PERSON_001", "job-1").unknown_tokens == ["PERSON_001"]
        assert v.purge(older_than_days=0, keep_scopes=("job-2",)) == 0
        assert v.purge(older_than_days=0) == 1 and v.size() == 0
        assert v.pseudonym("חדש", Category.PERSON, "job-2") == "PERSON_001"   # numbering restarts


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_dpapi_key_store_round_trip(tmp_path):                       # pragma: no cover
    from engine.vault import DpapiKeyStore
    store = DpapiKeyStore(tmp_path / "vault.key")
    key = store.load_or_create()
    assert len(key) == 32 and store.load_or_create() == key
    assert key not in (tmp_path / "vault.key").read_bytes()          # stored protected, not raw
    with EncryptedVault(tmp_path / "vault.db") as v:                 # default store on Windows = DPAPI
        t = v.pseudonym(NAME, Category.PERSON, DEVICE_SCOPE)
    with EncryptedVault(tmp_path / "vault.db") as v:
        assert v.restore(t, DEVICE_SCOPE).text == NAME


def test_non_windows_needs_explicit_insecure_opt_in(tmp_path):
    if sys.platform == "win32":
        pytest.skip("Windows uses DPAPI")
    with pytest.raises(OSError):
        EncryptedVault(tmp_path / "vault.db")
    EncryptedVault(tmp_path / "vault.db", allow_insecure=True).close()


def test_panel_launcher_pieces(tmp_path, monkeypatch):
    from engine.vault import panel
    assert panel.PANEL_HTML.is_file()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert panel.default_db_path() == tmp_path / "AgentGuard" / "vault.db"


@pytest.mark.parametrize("screen, size", [
    ((1536, 864), (560, 518)),       # 1080p laptop at 125%: 60% of the height
    ((2560, 1440), (560, 640)),      # big screen: preferred size
    ((800, 500), (480, 380)),        # tiny screen: never below the minimum
    ((None, None), (560, 640)),      # no screen info
])
def test_restore_window_fits_the_screen(screen, size):
    from engine.vault.panel import window_size
    assert window_size(*screen) == size


def test_restore_auto_understands_escaped_tokens(paths):
    with open_vault(paths) as v:
        v.pseudonym(NAME, Category.PERSON, "job:1")
        assert v.restore_auto(r"PERSON\_001")[0].text == NAME


def test_a_key_that_appeared_meanwhile_is_never_replaced(tmp_path, monkeypatch):
    """Another process creates the key between our check and our write: theirs must win."""
    path, theirs = tmp_path / "vault.key", b"k" * 32
    real = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: (path.write_bytes(theirs), False)[1]
                        if self == path else real(self))
    assert PlainFileKeyStore(path).load_or_create() == theirs == path.read_bytes()
    assert [p.name for p in tmp_path.iterdir()] == ["vault.key"]


def _open_once(db, barrier, errors):
    try:
        barrier.wait(20)
        EncryptedVault(Path(db), PlainFileKeyStore(Path(db).with_suffix(".key"))).close()
    except Exception as e:  # noqa: BLE001
        errors.put(repr(e))


def test_processes_creating_the_vault_together_all_succeed(tmp_path):
    ctx = mp.get_context("spawn")
    errors, barrier = ctx.Queue(), ctx.Barrier(4)
    ps = [ctx.Process(target=_open_once, args=(str(tmp_path / "vault.db"), barrier, errors)) for _ in range(4)]
    for p in ps:
        p.start()
    for p in ps:
        p.join(30)
    assert errors.empty() and all(p.exitcode == 0 for p in ps)
