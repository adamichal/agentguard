import threading

from conftest import make_event


def test_needs_token(client):
    assert client.post("/api/v1/events", json=[]).status_code == 401
    assert client.post("/api/v1/events", json=[], headers={"Authorization": "Bearer nope"}).status_code == 401


def test_revoked_token_is_403(client, device, admin_headers):
    client.post(f"/api/v1/admin/devices/{device['device_id']}/revoke", headers=admin_headers)
    assert client.post("/api/v1/events", json=[], headers=device["headers"]).status_code == 403


def test_accepts_and_counts(client, device):
    r = client.post("/api/v1/events", json=[make_event("a"), make_event("b")], headers=device["headers"])
    assert r.status_code == 200 and r.json() == {"accepted": 2, "duplicates": 0}


def test_resend_is_duplicate(client, device):
    batch = [make_event("a"), make_event("b")]
    client.post("/api/v1/events", json=batch, headers=device["headers"])
    r = client.post("/api/v1/events", json=batch + [make_event("c")], headers=device["headers"])
    assert r.json() == {"accepted": 1, "duplicates": 2}


def test_repeat_inside_one_batch(client, device):
    r = client.post("/api/v1/events", json=[make_event("a"), make_event("a")], headers=device["headers"])
    assert r.json() == {"accepted": 1, "duplicates": 1}


def test_empty_batch(client, device):
    assert client.post("/api/v1/events", json=[], headers=device["headers"]).json() == {"accepted": 0, "duplicates": 0}


def test_101_events_is_413(client, device):
    r = client.post("/api/v1/events", json=[make_event(f"e{i}") for i in range(101)], headers=device["headers"])
    assert r.status_code == 413


def test_100_events_is_ok(client, device):
    r = client.post("/api/v1/events", json=[make_event(f"e{i}") for i in range(100)], headers=device["headers"])
    assert r.json() == {"accepted": 100, "duplicates": 0}


def test_extra_field_is_422_and_not_echoed(client, device):
    r = client.post("/api/v1/events", json=[make_event("a", text="SECRET-CONTENT")], headers=device["headers"])
    assert r.status_code == 422 and "SECRET-CONTENT" not in r.text
    # nothing from the rejected batch was stored
    assert client.post("/api/v1/events", json=[make_event("a")], headers=device["headers"]).json()["accepted"] == 1


def test_not_an_array_is_422(client, device):
    assert client.post("/api/v1/events", json={"a": 1}, headers=device["headers"]).status_code == 422


def test_old_device_id_is_kept(client, device, admin_headers):
    client.post("/api/v1/events", json=[make_event("a", device_id="old-device")], headers=device["headers"])
    items = client.get("/api/v1/admin/events", headers=admin_headers).json()["items"]
    assert items[0]["device_id"] == "old-device"


def test_same_event_at_the_same_moment_is_stored_once(client, device):
    results = []

    def send():
        r = client.post("/api/v1/events", json=[make_event("same")], headers=device["headers"])
        results.append((r.status_code, r.json()["accepted"], r.json()["duplicates"]))

    threads = [threading.Thread(target=send) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(code == 200 for code, _, _ in results)
    assert sum(a for _, a, _ in results) == 1 and sum(d for _, _, d in results) == 7
