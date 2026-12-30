"""myfund.pl REST v1 client + own-wallet snapshot sync (Phase 2.3, #13).

Verified live 2026-12-30:
- ``getPortfele.php`` lists wallets (``status.code == "0"`` on success).
- ``getPortfel.php?portfel=<exact name>&format=json`` returns full snapshot
  (``tickers`` keyed dict with holdings); ``scope=portfel`` returns a cheap
  summary-only payload (no top-level status).
- Auth is ``apiKey`` in the query string; the key must never appear in logs,
  errors, or stored data.
- REST cannot reach public/community portfolios (only own wallets; public
  subscription tracking is gated on #46/#64).
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.config.settings import load_settings
from app.scheduler.runner import JobOutcome, redact_error_text

MYFUND_BASE_URL = "https://myfund.pl/API/v1"
USER_AGENT = "MarketMind/0.1 (+https://marketmind.tomaszbyczek.pl)"
WARSAW = ZoneInfo("Europe/Warsaw")


class MyFundError(Exception):
    """Base error for the myfund client/sync."""


class MyFundApiError(MyFundError):
    """Logical API error (HTTP 200 with non-zero status.code)."""

    def __init__(self, code: str, text: str) -> None:
        self.code = code
        self.text = text
        super().__init__(f"myfund API error code={code}: {text}")


class MyFundParseError(MyFundError):
    """Non-numeric value in a numeric field."""


def parse_myfund_number(value: Any) -> str | None:
    """Normalize hostile myfund numeric strings to exact decimal TEXT."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise MyFundParseError("myfund numeric field could not be parsed")
    if isinstance(value, (int, float)):
        value = str(value)
    text = str(value)
    text = text.replace("&nbsp;", "").replace("\u00a0", "").replace("\u202f", "")
    text = text.strip().replace(" ", "").replace("\u2212", "-")
    if not text:
        return None
    text = text.lstrip("+")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        raise MyFundParseError("myfund numeric field could not be parsed")
    return text


def _safe_error(exc: Exception, api_key: str | None) -> str:
    text = f"{type(exc).__name__}: {exc}"
    if api_key:
        text = text.replace(api_key, "***")
    return redact_error_text(text)[:500]


def _check_status(data: dict[str, Any], *, required: bool = False) -> None:
    status = data.get("status")
    if not isinstance(status, dict):
        if required:
            raise MyFundApiError("missing", "response has no status")
        return
    code = str(status.get("code", "")).strip()
    if code == "0":
        return
    if not required and not code:
        return
    raise MyFundApiError(code or "missing", str(status.get("text") or ""))


class MyFundClient:
    """Thin myfund REST v1 client; never logs/exposes the API key."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = MYFUND_BASE_URL,
        client: httpx.Client | None = None,
        timeout: float = 60.0,
    ) -> None:
        if not api_key:
            raise MyFundError("MYFUND_API_KEY is not configured")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = client
        self._timeout = timeout

    def _get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_params = {"apiKey": self._api_key, "format": "json"}
        if params:
            request_params.update(params)
        url = f"{self._base_url}/{endpoint}"
        headers = {"User-Agent": USER_AGENT}
        try:
            if self._client is None:
                with httpx.Client(timeout=self._timeout, headers=headers) as http:
                    response = http.get(url, params=request_params)
            else:
                response = self._client.get(url, params=request_params, headers=headers)
        except httpx.HTTPError as exc:
            # Never include the URL (apiKey query param) in the error chain.
            raise MyFundError(f"myfund {endpoint} request failed: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise MyFundError(f"myfund {endpoint} returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise MyFundError(f"myfund {endpoint} returned non-JSON response") from None
        if not isinstance(data, dict):
            raise MyFundError(f"myfund {endpoint} returned unexpected JSON shape")
        return data

    def list_portfolios(self) -> list[dict[str, Any]]:
        data = self._get("getPortfele.php")
        _check_status(data, required=True)
        rows = data.get("portfele") or []
        if not isinstance(rows, list):
            raise MyFundError("myfund getPortfele returned unexpected portfele shape")
        return [row for row in rows if isinstance(row, dict)]

    def get_portfolio(self, name: str, *, scope: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"portfel": name}
        if scope:
            params["scope"] = scope
        data = self._get("getPortfel.php", params)
        if scope is None:
            _check_status(data, required=True)
            if "tickers" not in data or not isinstance(data["tickers"], (dict, list)):
                raise MyFundError("myfund getPortfel response missing tickers")
        else:
            _check_status(data, required=False)
        return data

    def get_portfolio_summary(self, name: str) -> dict[str, Any]:
        data = self.get_portfolio(name, scope="portfel")
        summary = data.get("portfel")
        return summary if isinstance(summary, dict) else {}


def sync_myfund(
    conn: sqlite3.Connection,
    api_key: str | None = None,
    *,
    client: MyFundClient | None = None,
    now: datetime | None = None,
) -> JobOutcome:
    """Sync own wallets + holdings snapshots into portfolios/holdings.

    Fetches all wallets first (no DB transaction held across network I/O),
    then writes snapshots inside one transaction with per-wallet savepoints.
    One ``as_of`` per portfolio sync (Warsaw today); per-ticker quote dates
    stay in ``raw_json``. Caller commits (job runner does on success).
    """
    if client is None:
        if not api_key:
            raise MyFundError("MYFUND_API_KEY is not configured")
        client = MyFundClient(api_key)
    now = now or datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    as_of = now.astimezone(WARSAW).date().isoformat()

    wallets = client.list_portfolios()
    fetched: list[tuple[str, dict[str, Any] | None, str | None]] = []
    for wallet in wallets:
        name = str(wallet.get("nazwa") or "").strip()
        if not name:
            continue
        try:
            data = client.get_portfolio(name)
        except Exception as exc:  # noqa: BLE001 - per-wallet fetch isolation
            fetched.append((name, None, _safe_error(exc, api_key)))
        else:
            fetched.append((name, data, None))

    if fetched and all(data is None for _, data, _ in fetched):
        raise MyFundError(f"all {len(fetched)} myfund wallets failed to sync")

    started_tx = False
    if not conn.in_transaction:
        conn.execute("BEGIN")
        started_tx = True

    per_wallet: dict[str, dict[str, Any]] = {}
    totals = {"portfolios": 0, "holdings": 0, "failed": 0}
    failed = 0

    for name, data, fetch_error in fetched:
        if data is None:
            per_wallet[name] = {"holdings": 0, "error": fetch_error}
            failed += 1
            totals["failed"] += 1
            continue
        result: dict[str, Any] = {"holdings": 0, "as_of": as_of}
        conn.execute("SAVEPOINT myfund_wallet")
        try:
            _check_status(data, required=True)
            raw_tickers = data.get("tickers")
            if not isinstance(raw_tickers, (dict, list)):
                raise MyFundError("myfund getPortfel response missing tickers")
            portfolio_meta = data.get("portfel")
            base_currency = "PLN"
            if isinstance(portfolio_meta, dict):
                raw_currency = str(portfolio_meta.get("waluta") or "").strip()
                if raw_currency:
                    base_currency = raw_currency
            conn.execute(
                """
                INSERT INTO portfolios
                    (source, external_id, name, tier, base_currency, last_synced_at)
                VALUES ('myfund', ?, ?, NULL, ?, ?)
                ON CONFLICT (source, external_id) DO UPDATE SET
                    name = excluded.name,
                    base_currency = excluded.base_currency,
                    last_synced_at = excluded.last_synced_at
                """,
                (name, name, base_currency, now_iso),
            )
            row = conn.execute(
                "SELECT id FROM portfolios WHERE source = 'myfund' AND external_id = ?",
                (name,),
            ).fetchone()
            portfolio_id = int(row["id"])

            if isinstance(raw_tickers, dict):
                ticker_rows = list(raw_tickers.values())
            else:
                ticker_rows = raw_tickers

            prepared: list[tuple[str, str | None, str | None, str | None, str]] = []
            for ticker_obj in ticker_rows:
                if not isinstance(ticker_obj, dict):
                    continue
                ticker = str(
                    ticker_obj.get("tickerClear")
                    or ticker_obj.get("chartTicker")
                    or ticker_obj.get("nazwa")
                    or ""
                ).strip()
                if not ticker:
                    continue
                units = parse_myfund_number(ticker_obj.get("liczbaJednostek"))
                avg_cost = parse_myfund_number(ticker_obj.get("cenaZakupu"))
                currency = str(ticker_obj.get("walutaWaloru") or "").strip() or base_currency
                raw_json = json.dumps(
                    ticker_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                )
                prepared.append((ticker, units, avg_cost, currency, raw_json))

            conn.execute(
                "DELETE FROM holdings WHERE portfolio_id = ? AND as_of = ?",
                (portfolio_id, as_of),
            )
            for ticker, units, avg_cost, currency, raw_json in prepared:
                conn.execute(
                    """
                    INSERT INTO holdings
                        (portfolio_id, ticker, units, avg_cost, currency, as_of, raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (portfolio_id, ticker, units, avg_cost, currency, as_of, raw_json),
                )
            result["holdings"] = len(prepared)
            totals["portfolios"] += 1
            totals["holdings"] += len(prepared)
        except Exception as exc:  # noqa: BLE001 - per-wallet DB isolation
            conn.execute("ROLLBACK TO myfund_wallet")
            conn.execute("RELEASE myfund_wallet")
            failed += 1
            totals["failed"] += 1
            result = {"holdings": 0, "error": _safe_error(exc, api_key)}
        else:
            conn.execute("RELEASE myfund_wallet")
        per_wallet[name] = result

    if per_wallet and failed == len(per_wallet):
        if started_tx:
            conn.rollback()
        raise MyFundError(f"all {len(per_wallet)} myfund wallets failed to sync")
    status = "partial" if failed else "ok"
    return JobOutcome(counts={"wallets": per_wallet, "totals": totals}, status=status)


def collect_myfund_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: sync owner myfund wallets from env config."""
    settings = load_settings()
    return sync_myfund(conn, settings.myfund_api_key)
