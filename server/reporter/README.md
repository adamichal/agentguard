# AgentGuard EventReporter

The library the local agent calls to report metadata events to the server (`EventReporter` in
`contracts/agentguard_contracts/interfaces.py`, server side: contract 8, `POST /api/v1/events`).

```python
reporter.report(event)   # MetadataEvent in; returns at once; the event is already safe on disk
reporter.flush(5)        # try to send what is queued right now, at most 5 seconds; returns how many were sent
```

## Principles

1. **Never lose an event.** `report()` writes to a durable queue (SQLite) before it returns. A crash, a power cut or a
   server outage cannot lose it.
2. **Never hold the employee up.** Sending happens on a background thread. `report()` and `flush()` are bounded in time.
3. **An event is sensitive even without content** (who, when, which risk). Each one is encrypted before it touches the
   disk: DPAPI, user scope, on Windows.
4. **Resending is always safe.** The server ignores a repeated `event_id`.
5. **No content in logs.** Only counts and status codes.

## How it behaves

| Server says | The reporter |
|---|---|
| 2xx | removes the batch from the queue (a duplicate counts as delivered) |
| network error, 5xx, anything unexpected | keeps the events, waits 5s, 10s, 20s ... up to 15 min (small random jitter), never gives up |
| 429 / 503 with `Retry-After` | waits what the server asked, but at most 1 hour |
| 401 / 403 (token revoked) | **keeps everything**, stops, looks again every hour, calls `on_auth_failed` once. `resume()` retries now (e.g. after re-enrolling) |
| 400 / 413 / 422 | sends the batch's events one by one; an event the server still refuses goes to `<queue>.rejected.jsonl` (id, reason, time, never content) and the rest continue |

Other rules: events leave in batches of up to 100 (contract 8), about a second after the first one is reported so
events that come together travel together; a timer drains the backlog every minute and at start-up. The queue holds
at most 20,000 events or 90 days; beyond that the oldest are dropped and counted (`status()["dropped_total"]`).
An event that does not validate as `MetadataEvent` (an extra field, for example) is refused by `report()` and never queued.

## Use

```python
from agentguard_reporter import HttpTransport, QueuedReporter

transport = HttpTransport("https://agentguard.example", token_provider=lambda: load_device_token(identity))
reporter = QueuedReporter(data_dir / "events.db", transport, on_auth_failed=show_in_tray)
reporter.report(event)          # starts the sender thread on first use
...
reporter.close(flush_timeout=3) # on shutdown
```

`status()` returns counts only (queued, sent, rejected, dropped, auth_failed, retry_in): safe for the tray.
On anything but Windows pass `protector=PlainProtector()` (not encryption; tests and development only).

## Develop in isolation

Nothing here imports from `agent/`. Two stand-ins replace the neighbours:

- `reporter_mocks/mock_server.py`: `POST /api/v1/events` as contract 8 specifies it, with switches to misbehave
  (`script(503, times=2, retry_after=1)`, `poison(event_id)`, `revoke()`, `max_batch`).
- `reporter_mocks/mock_agent.py`: `make_event()` and `MockAgent.scan_done()`, which report events the way the agent does.

```
python -m reporter_mocks.mock_agent   # from server/reporter: a short demo with a failing server
python -m pytest server/reporter      # from the repo root
```

## Not done yet

- Wiring into the agent (replacing `JsonlReporter` in `agent/pipeline`): needs the agent's server address and `load_device_token`.
- The request and answer of `POST /api/v1/events` are now modelled in `contracts/agentguard_contracts/server_api.py`
  (`EventBatch`, `EventBatchResponse`, with schemas and examples). It is a change to `contracts/`, so it needs the
  consumers' approval in a PR. The answer is modelled as two counts; the design doc only says `{accepted, duplicates}`,
  so confirm that. The reporter itself treats any 2xx as "the whole batch was taken".
- After re-enrolling, `device_id` changes (see `agent/pipeline/enroll.py`). Events already queued carry the old one:
  the server has to decide whether it accepts them.
