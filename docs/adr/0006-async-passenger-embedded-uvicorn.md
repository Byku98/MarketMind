# 0006 — Async app under Passenger via embedded uvicorn

## Status

Accepted, 2026-11-30. Amended 2026-12-23: the local smoke is the WSGI-shim
test (`tests/test_passenger_wsgi.py`) instead of gunicorn.

## Context

Production is SEOHost shared hosting: LiteSpeed fronts Passenger, which boots
the app from a WSGI entry file (`passenger_wsgi.py`) — it does not run
arbitrary commands or natively speak ASGI. The app is I/O-bound by nature
(HTTP collectors, RSS fetches, LLM calls, webhook delivery) and runs an
in-process APScheduler (design-tree Q10, AGENTS.md invariant #6). The
deployment pattern is the one already proven in `../NetVisor` on the same
host; this ADR trusts that recorded precedent and does not re-verify the
host internals.

## Decision

- The FastAPI app is **async throughout**: collectors use `httpx.AsyncClient`,
  the scheduler is `AsyncIOScheduler` (in-process), Discord delivery is
  async.
- Deployment wraps it in `passenger_wsgi.py`, which boots uvicorn on a
  localhost port in a background thread and proxies WSGI → ASGI — the
  NetVisor precedent, copied as recorded.
- Local development runs plain `uvicorn app.main:app` — no Passenger shim
  outside production (roadmap 5.1 adds a gunicorn-based Passenger-like
  smoke to catch env drift before deploy).

## Consequences

- One async codebase from collectors to delivery — no sync/async fork of
  collector logic to maintain; the async choice is the one that matches
  Phase 2's workload shape.
- The single process runs both web and scheduler (Q10): event-loop
  discipline matters — no blocking calls inside async handlers or jobs;
  the XLS parsing job (xlrd for GPW's legacy BIFF8 `.xls`; amended 2026-12-30
  from openpyxl after live source verification) is CPU-bound and must run in
  an executor thread, not the loop.
- The WSGI shim is a permanent, small piece of moving parts (thread +
  localhost port) — documented in `passenger_wsgi.py` itself and covered by
  the 5.1 smoke test.
- Scheduled jobs and web requests share one event loop; a stuck collector
  can delay request handling — mitigated by per-job timeouts and failure
  isolation (roadmap 2.5), not by process separation.

## Rejected alternatives

- **Sync endpoints + `requests`** — would work for MVP traffic, but forces a
  sync scheduler with thread-pool collectors, and Phase 3's LLM calls
  (long, I/O-bound, batched) would need async anyway — forking the collector
  code paths later is worse than choosing async now.
- **Assuming LiteSpeed speaks ASGI natively** — it does not on this host;
  Passenger's Python app model is WSGI-only, hence the shim rather than a
  direct ASGI mount.
- **Separate worker process / Docker** — shared hosting gives neither; the
  in-process scheduler is a settled constraint (design-tree Q10), not an
  open choice.
- **Gunicorn + uvicorn workers in prod** — Passenger controls process
  lifecycle; the embedded-uvicorn shim is what fits inside that model.
