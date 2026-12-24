"""Dev helper for start.ps1: prints a fresh enrollment code from the LOCAL dev server.

Logs in as the dev manager (user / password / TOTP secret from the server README, or from the environment),
adds the employee to the list checked at enrollment, creates a one-day code and prints only the code.
Development only: against a real server the dev credentials do not work, and that is intended.
"""
import json
import os
import sys
import urllib.error
import urllib.request

import pyotp

SERVER = os.environ.get("AG_SERVER", "http://127.0.0.1:8000").rstrip("/")
USER = os.environ.get("ADMIN_USERNAME", "admin")
PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin-dev-password")
TOTP_SECRET = os.environ.get("ADMIN_TOTP_SECRET", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")


def call(path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(SERVER + "/api/v1/admin" + path,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers=headers, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def main() -> int:
    employee = sys.argv[1] if len(sys.argv) > 1 else "E-17"
    try:
        token = call("/login", {"username": USER, "password": PASSWORD,
                                "totp": pyotp.TOTP(TOTP_SECRET).now()})["token"]
        call("/employees", {"employee_ids": [employee]}, token)
        print(call("/enroll-codes", {"valid_days": 1}, token)["code"])
        return 0
    except urllib.error.HTTPError as e:
        print(f"server answered {e.code} (wrong dev credentials?)", file=sys.stderr)
    except OSError as e:
        print(f"server not reachable: {e}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
