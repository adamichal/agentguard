# AgentGuard EventReporter

The library the local agent calls to report metadata events to the server (`EventReporter` in
`contracts/agentguard_contracts/interfaces.py`, server side: contract 8, `POST /api/v1/events`).

```python
reporter.report(event)   # MetadataEvent in; returns at once; the event is already safe on disk
reporter.flush(5)        # try to send what is queued right now, at most 5 seconds; returns how many were sent
```

## Principles

1. **Never lose an event.** `report()` writes to a durable queue (SQLite) before it returns. A crash, a power cut or a
   server outage cannot lose it (the queue file commits with `synchronous=FULL`; with WAL's default `NORMAL` a power cut could
   lose the latest commits).
2. **Never hold the employee up.** Sending happens on a background thread. `report()` and `flush()` are bounded in time.
3. **An event is sensitive even without content** (who, when, which risk). Each one is encrypted before it touches the
   disk: DPAPI, user scope, on Windows.
4. **Resending is always safe.** The server ignores a repeated `event_id`.
5. **No content in logs.** Only counts and status codes.

## How it behaves

| Server says | The reporter |
|---|---|
| 2xx with valid counts (`accepted` and `duplicates`, whole numbers >= 0) | removes the batch from the queue (a duplicate counts as delivered). It also checks that `accepted + duplicates` equals the number of events sent (contract 8). If it does not, it logs a warning (counts only) and adds to `status()["count_mismatch_total"]`; the batch is still treated as delivered |
| 2xx **without** valid counts (a Wi-Fi login page, a proxy) | **not a delivery**: keeps the events, adds to `status()["bad_answer_total"]` and waits like after any failure. Sending again is safe |
| 3xx (redirect) | never followed, so the device token cannot be sent to another host. It is an ordinary failure: the events stay queued |
| network error, 5xx, a malformed HTTP answer, anything unexpected | keeps the events, waits 5s, 10s, 20s ... up to 15 min (small random jitter), never gives up |
| 429 / 503 with `Retry-After` | waits what the server asked, but at most 1 hour |
| 401 / 403 (token revoked) | **keeps everything**, stops, looks again every hour, calls `on_auth_failed` once. `resume()` retries now (e.g. after re-enrolling) |
| 400 / 413 / 422 | sends the batch's events one by one. If the server accepts the others, the event it still refuses is set aside in a `.rejected.jsonl` file next to the queue, e.g. `events.rejected.jsonl` (id, reason, time, never content), and the rest continue. If it refuses **all** of them (or a lone event right after it refused one), the cause looks systematic, for example another contract version: **nothing is set aside** (but first it tries the newest queued event: if the server takes that one, the refused ones really are wrong and are set aside), the events stay queued, it waits like after any failure and `status()["server_refusing"]` is true |

Other rules: events leave in batches of up to 100 (contract 8), about a second after the first one is reported so
events that come together travel together; a timer drains the backlog every minute and at start-up. The queue holds
at most 20,000 events or 90 days; beyond that the oldest are dropped and counted (`status()["dropped_total"]`).
An event that does not validate as `MetadataEvent` (an extra field, for example) is refused by `report()` and never queued.

An event that cannot be decrypted right now (for example a temporary DPAPI failure) is **kept** in the queue, skipped, and
tried again in the next round (`status()["undecryptable_queued"]`). It never blocks the events behind it. `flush(timeout)`
checks its deadline before every request, so it returns in about `timeout` seconds even when the server is slow.

Damaged queue file: if `events.db` is not a valid SQLite file (a bad shutdown, a bad copy), it is renamed to
`events.corrupt-<time>.db`, a new queue starts, an error is logged and `status()["queue_recovered"]` is true. A file that is
merely locked or unreadable is not treated as damaged. Waits and deadlines use the monotonic clock, so changing the PC's
clock does not stretch or skip them; only the age limit and log times use the wall clock.

Concurrency: `report()` is safe to call from any number of threads. Sending is done by one background thread, one request
at a time (the volume is low, and one request keeps retry and ordering simple); `flush()` takes the same lock, so an
event is never sent by two requests at once. The server must still be safe against the same `event_id` arriving twice
at the same moment (a unique constraint on `event_id`).

## What is in each file

`agentguard_reporter/` (the library):

| file | what it does |
|---|---|
| `reporter.py` | `QueuedReporter`: the `EventReporter` the agent calls. `report()` validates and queues, a background thread sends with retries, `flush()` sends now, `status()` reports counts. All the behaviour in the table above lives here. |
| `event_queue.py` | `EventQueue`: the durable queue, a SQLite file. Add, peek the oldest, delete, count, trim by size and age. It stores opaque encrypted blobs and never reads them. |
| `protector.py` | Encryption of each event before it is written to the queue. `Protector` is the interface (`protect` / `unprotect`); `DpapiProtector` uses Windows DPAPI (user scope: only the same Windows user can decrypt); `PlainProtector` does no encryption and is for tests and development off Windows only; `default_protector()` returns DPAPI. |
| `transport.py` | `HttpTransport`: one HTTPS `POST /api/v1/events` with the Bearer token, returning a `SendResult` (status, `Retry-After`, body). Status 0 means no answer (network error). It refuses non-https addresses except localhost. It knows nothing about queues or retries. |
| `__init__.py` | The names you import: `QueuedReporter`, `HttpTransport`, `PlainProtector`, `DpapiProtector` and the rest. |

Around it: `reporter_mocks/` (stand-in server and agent, see below), `tests/` (33 tests), `conftest.py` (makes the tests run
from a plain checkout), `pyproject.toml`.

## Use

```python
from agentguard_reporter import HttpTransport, QueuedReporter

# the token is read on every send, so a token from a new enrollment is used without restarting the agent
transport = HttpTransport("https://agentguard.example", token_provider=lambda: load_device_token(load_identity()))
reporter = QueuedReporter(data_dir / "events.db", transport, on_auth_failed=show_in_tray)
reporter.report(event)          # starts the sender thread on first use
...
reporter.close(flush_timeout=3) # on shutdown
```

`status()` returns counts only, safe for the tray:

| field | meaning |
|---|---|
| `queued` | events waiting on disk right now |
| `sent_total` | events the server confirmed since the reporter started |
| `rejected_total` | events set aside because the server refused them |
| `dropped_total` | events deleted because the queue was full or older than 90 days |
| `auth_failed` | the server rejected the device token |
| `server_refusing` | the server refuses the events themselves (400/413/422) in a way that looks systematic; they are kept |
| `queue_recovered` | the queue file was damaged at start-up and a new one was started |
| `retry_in` | seconds until the next try after a failure (0 = nothing is waiting) |

On anything but Windows pass `protector=PlainProtector()` (not encryption; tests and development only).
The library needs `agentguard_contracts` importable (`pip install -e contracts`; the tests and mocks add it by themselves).

## Develop in isolation

Nothing here imports from `agent/`. Two stand-ins replace the neighbours:

- `reporter_mocks/mock_server.py`: `POST /api/v1/events` as contract 8 specifies it, with switches to misbehave
  (`script(503, times=2, retry_after=1)`, `poison(event_id)`, `revoke()`, `max_batch`).
- `reporter_mocks/mock_agent.py`: `make_event()` and `MockAgent.scan_done()`, which report events the way the agent does.

```
python -m reporter_mocks.mock_agent   # from server/reporter, or press Run on the file: a short demo with a failing server
python -m pytest server/reporter      # from the repo root
```

## Not done yet

- **Wiring into the agent** (replacing `JsonlReporter` in `agent/pipeline/assembly.py`). The agent side needs to: build
  the transport with a `token_provider` that reads the identity on every call, call `close(flush_timeout=3)` on
  shutdown, show `on_auth_failed` in the tray, and make sure a reinstall does not delete the queue file.
- **The server** (`POST /api/v1/events`, enrollment, console) does not exist yet; the mock follows the contract.
- The request and answer of `POST /api/v1/events` are modelled in `contracts/agentguard_contracts/server_api.py`
  (`EventBatch`, `EventBatchResponse`, with schemas and examples). It is a change to `contracts/`, so it needs the
  consumers' approval in a PR. The answer is modelled as two counts; the design doc only says `{accepted, duplicates}`,
  so confirm that. The reporter treats a 2xx as delivered only when the answer has valid `accepted` and `duplicates` counts.
- **Who an event belongs to** (decided, written in `server_api.py`): `employee_id` is typed at install and is not
  authenticated, the server only checks that it exists. After re-enrolling, `device_id` changes and queued events keep the
  old one; the server accepts them (it checks the token and the organization, not that `device_id` matches).
