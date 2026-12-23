import threading


def _code(client, admin_headers):
    return client.post("/api/v1/admin/enroll-codes", headers=admin_headers).json()["code"]


def test_enroll_returns_device(client, admin_headers):
    r = client.post("/api/v1/enroll", json={"enroll_code": _code(client, admin_headers), "employee_id": "E-17",
                                            "hostname": "PC"})
    assert r.status_code == 200 and set(r.json()) == {"device_id", "device_token"}


def test_code_is_one_use(client, admin_headers):
    body = {"enroll_code": _code(client, admin_headers), "employee_id": "E-17", "hostname": "PC"}
    assert client.post("/api/v1/enroll", json=body).status_code == 200
    assert client.post("/api/v1/enroll", json=body).status_code == 403


def test_code_accepts_spaces_and_lowercase(client, admin_headers):
    code = _code(client, admin_headers)
    r = client.post("/api/v1/enroll", json={"enroll_code": f" {code.lower()} ", "employee_id": "E-17", "hostname": "PC"})
    assert r.status_code == 200


def test_unknown_employee_does_not_burn_the_code(client, admin_headers):
    code = _code(client, admin_headers)
    bad = client.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-999", "hostname": "PC"})
    assert bad.status_code == 403
    good = client.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-17", "hostname": "PC"})
    assert good.status_code == 200


def test_wrong_code_and_revoked_code(client, admin_headers):
    assert client.post("/api/v1/enroll", json={"enroll_code": "NOPE", "employee_id": "E-17", "hostname": "PC"}
                       ).status_code == 403
    code = _code(client, admin_headers)
    code_id = client.get("/api/v1/admin/enroll-codes", headers=admin_headers).json()[0]["code_id"]
    assert client.delete(f"/api/v1/admin/enroll-codes/{code_id}", headers=admin_headers).status_code == 204
    assert client.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-17", "hostname": "PC"}
                       ).status_code == 403


def test_enrolling_twice_gives_a_new_device_and_both_tokens_work(client, admin_headers):
    ids, headers = [], []
    for _ in range(2):
        r = client.post("/api/v1/enroll", json={"enroll_code": _code(client, admin_headers), "employee_id": "E-17",
                                                "hostname": "PC"}).json()
        ids.append(r["device_id"])
        headers.append({"Authorization": f"Bearer {r['device_token']}"})
    assert ids[0] != ids[1]
    assert all(client.post("/api/v1/events", json=[], headers=h).status_code == 200 for h in headers)


def test_same_code_at_the_same_moment_enrolls_once(client, admin_headers):
    code, codes = _code(client, admin_headers), []

    def go():
        codes.append(client.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-17",
                                                         "hostname": "PC"}).status_code)

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200] + [403] * 5
