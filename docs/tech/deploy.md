# Deploying MarketMind to SEOHost.pl (shared hosting, Passenger)

Status: skeleton ready (Phase 5.1, #41). Verified against the NetVisor
precedent on the same host; the MarketMind subdomain/app itself still needs
the one-time server setup below and DNS/TLS (#48).

## Layout

Mirror the NetVisor layout:

| Piece | Where |
|---|---|
| Passenger app | `/domains/marketmind.tomaszbyczek.pl/backend/` (or `FTP_SERVER_DIR`) |
| App entry | `passenger_wsgi.py`, entry point `application` |
| Server secrets | `/backend/.env` (never uploaded, never committed) |
| SQLite DB / logs | `/backend/data/`, `/backend/logs/` (never uploaded/deleted) |
| Public showcase (Phase 4) | `/public_html/` (static export, later) |

## One-time server setup (user)

1. **DNS/subdomain (#48):** point `marketmind.tomaszbyczek.pl` at SEOHost and
   enable the DirectAdmin subdomain; issue TLS certificate.
2. **Python app in DirectAdmin** (Aplikacje internetowe → Utwórz aplikację):
   - Python **3.13**
   - App dir: `/domains/marketmind.tomaszbyczek.pl/backend`
   - URL: `marketmind.tomaszbyczek.pl` + path `/backend`
   - Startup file: `passenger_wsgi.py`, entry point: `application`
3. **Virtualenv deps:** activate the app venv from DirectAdmin, then
   `pip install -r /domains/marketmind.tomaszbyczek.pl/backend/requirements.txt`.
4. **Server `.env`:** create `/backend/.env` from `.env.example` and fill
   `SECRET_MASTER_KEY` (Fernet key), `APP_ADMIN_PASSWORD` (required by current
   Phase 1 code until ADR 0008 cleanup), `APP_ENV=production`; later phases add
   `MYFUND_API_KEY`, `DISCORD_*`, `LLM_*`.
5. **GitHub repo config** (don't paste secrets in chat):
   - secrets: `FTP_HOST`, `FTP_USER`, `FTP_PASS` (SEOHost FTP account)
   - optional vars: `FTP_SERVER_DIR` (default `/backend/`), `HEALTH_URL`
     (default `https://marketmind.tomaszbyczek.pl/backend/health`)
   - create the `production` environment in the repo if you want deploy
     approvals/restrictions.

## Release flow (tag-driven, like NetVisor)

Push a semver tag on `main` (with the user's approval — production-facing):

```sh
git tag v0.1.0
git push origin v0.1.0
```

The `Release pipeline` workflow runs:

1. **Gates** — ruff + pytest.
2. **Build** — packages `app/`, `passenger_wsgi.py`, `requirements.txt`,
   `pyproject.toml`, `.env.example` (never `.env`, `data/`, `logs/`, `.venv`).
3. **Release** — creates/updates GitHub Release `vX.Y.Z` with the package
   attached (permanent rollback source).
4. **Deploy** — upload-only FTP(S) sync into `FTP_SERVER_DIR`; never deletes
   server files (`dangerous-clean-slate` off).
5. **Signal manual restart** — restart the app in DirectAdmin (Passenger
   re-reads code and env only on restart).
6. **Smoke** — waits for the manual restart, then polls `/health` until 200
   (fails loudly if the site never comes up).

## Local smoke (Passenger-like)

`passenger_wsgi.py` can be exercised locally without Passenger by calling the
WSGI application after loading server env, e.g. set `APP_ENV=local` and a
valid `SECRET_MASTER_KEY`/`APP_ADMIN_PASSWORD` in `.env`, then import
`passenger_wsgi.application` and request `/health` with a WSGI environ. The
embedded uvicorn thread serves the same `app.main:app` FastAPI app.

## Rollback

Every release keeps `marketmind-backend-package.tar.gz` as a release asset.
Download the last-known-good tag's asset, extract and upload it over FTP to
`/backend/` (same paths the deploy job uses), restart in DirectAdmin, verify
`/health` returns 200. Never delete server `data/`, `.env`, or `logs/`.

## Notes / limits

- Current Phase 1 app still exposes admin routes until the ADR 0008 cleanup
  task removes them; do not link them publicly.
- `marketmind.tomaszbyczek.pl` DNS is not set up yet as of 2026-12-23.
- Server-side `.env` is the dependable env channel on this host (DirectAdmin
  panel env vars do not reliably reach the Passenger process — NetVisor
  finding).
- One env var the app needs is the Fernet master key; rotating it invalidates
  encrypted per-subscriber myfund credentials (future Phase 6).
