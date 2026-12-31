# Deploying MarketMind to SEOHost.pl (shared hosting, Passenger)

Status: **live** — `v0.2.0` deployed 2026-12-31 (`/health` green: Phase 2
collectors, scheduler, migrations 0002/0003, seed catalog). Server deps
(`xlrd`, `feedparser`, `readability-lxml`, `lxml`) installed in the
DirectAdmin venv and owner `MYFUND_API_KEY` present in `backend/.env`.
Phase 5.1/#41 and 5.5/#48 done; remaining Phase 5: CI/CD exit (#42),
rollback drill (#43), monitoring (#44).
Follows the NetVisor precedent on the same host; `marketmind.tomaszbyczek.pl`
is live with TLS in DirectAdmin.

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
   Repeat this after any release that changes `requirements.txt` (see
   Release flow). CI/release gates fail if `requirements.txt` and
   `pyproject.toml` dependencies drift apart.
4. **Server `.env`:** create `/backend/.env` from `.env.example` and fill
   `SECRET_MASTER_KEY` (Fernet key), `APP_ADMIN_PASSWORD` (required by current
   Phase 1 code until ADR 0008 cleanup), `APP_ENV=production`; later phases add
   `MYFUND_API_KEY`, `DISCORD_*`, `LLM_*`. If `/backend/health` returns 404
   while the app is running, also set `MARKETMIND_BASE_PATH=/backend`.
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

1. **Gates** — ruff + pytest, tag commit is on `main`, `requirements.txt`
   matches `pyproject.toml` dependencies.
2. **Build** — packages `app/`, `passenger_wsgi.py`, `requirements.txt`,
   `pyproject.toml`, `.env.example`, and a generated `build_info.json`
   (`version` = tag, `commit` = SHA). Never `.env`, `data/`, `logs/`, `.venv`.
3. **Release** — creates/updates GitHub Release `vX.Y.Z` with the package
   attached (permanent rollback source).
4. **Deploy** — upload-only FTP sync into `FTP_SERVER_DIR`; never deletes
   server files (`dangerous-clean-slate` off). Plain FTP is used because
   NetVisor proved it reliable on this host — switch the workflow to
   `protocol: ftps` + `security: strict` if SEOHost confirms FTPS works on
   your account.
5. **Signal manual restart** — restart the app in DirectAdmin (Passenger
   re-reads code and env only on restart).
6. **Smoke** — waits for the manual restart, then polls `/health` until it
   returns 200 **and** reports `version` equal to the pushed tag. A still-old
   process answering 200 is not accepted as green.

**Dependencies changed in a release?** After deploy, before/at restart,
activate the app venv and run `pip install -r /backend/requirements.txt`
again. The workflow cannot run pip on shared hosting, so the smoke may fail
until the new dependency is installed.

CI (`ci.yml`) runs the same gates on every pull request and push to `main`.
The `production` GitHub environment can be configured to require manual
approval for the deploy job.

## Local smoke (Passenger-like)

`tests/test_passenger_wsgi.py` exercises the shim end-to-end: it calls the
WSGI `application` for `/backend/health` with a `/backend` mount prefix and
asserts 200 + `status: ok` from the embedded uvicorn thread. Run it with
`pytest`. For a manual check, set `APP_ENV=local` plus a valid
`SECRET_MASTER_KEY`/`APP_ADMIN_PASSWORD` in `.env`, import
`passenger_wsgi.application`, and request `/health` with a WSGI environ.

## Rollback

Every release keeps `marketmind-backend-package.tar.gz` as a release asset.
Download the last-known-good tag's asset, extract and upload it over FTP to
`/backend/` (same paths the deploy job uses), restart in DirectAdmin, verify
`/health` returns 200. Never delete server `data/`, `.env`, or `logs/`.

## Notes / limits

- Current Phase 1 app still exposes admin routes until the ADR 0008 cleanup
  task removes them; do not link them publicly.
- Server setup verified 2026-12-30: FTP account `marketmindftp@tomaszbyczek.pl`
  (home = domain root, `FTP_HOST=h65.seohost.pl`), app at
  `/home/srv94329/domains/marketmind.tomaszbyczek.pl/backend` (Python 3.13
  Passenger). Keep `FTP_SERVER_DIR` unset — the default `/backend/` is right;
  a future frontend gets its own deploy step to `/public_html/`.
- The DirectAdmin "install requirements" button was unavailable for this app
  (NetVisor's worked); install from the terminal in the app venv:
  `source /home/srv94329/virtualenv/domains/marketmind.tomaszbyczek.pl/backend/3.13/bin/activate`
  then `pip install -r ~/domains/marketmind.tomaszbyczek.pl/backend/requirements.txt`.
- `backend/.env` must exist on the server before the first boot — the app
  refuses to start without `SECRET_MASTER_KEY` and `APP_ADMIN_PASSWORD`. If
  it is missing, recreate it from `.env.example` (never upload it).
- `public_html/backend/.htaccess` is the DirectAdmin-generated Passenger mount
  for `/backend` — keep it; it is not a deploy artifact.
- Repo config: keep `HEALTH_URL` as a repository **variable** (`vars.HEALTH_URL`)
  or rely on the default; a secret of that name is ignored by the workflow.
- DirectAdmin placeholder `passenger_wsgi.py` recursion errors in `stderr.log`
  are stale once the deployed code lands; the real boot error is printed as
  `MarketMind WSGI boot error: ...` by the shim.
- Server-side `.env` is the dependable env channel on this host (DirectAdmin
  panel env vars do not reliably reach the Passenger process — NetVisor
  finding).
- One env var the app needs is the Fernet master key; rotating it invalidates
  encrypted per-subscriber myfund credentials (future Phase 6).
