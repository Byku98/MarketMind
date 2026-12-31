"""Single gateway to LLM clients (ADR 0002 token economy, Phase 3.2 #29).

Nothing outside this module may talk to a model provider. Every call is
logged to ``llm_calls`` (task, model, tokens_in, tokens_out, cost_est,
created_at) immediately so spend stays auditable even if the caller later
fails. API keys are never included in errors or persisted rows.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.config.settings import Settings


class LlmBudgetError(Exception):
    """Base error for the LLM gateway."""


class LlmNotConfiguredError(LlmBudgetError):
    """Required LLM settings are missing."""


class LlmCallError(LlmBudgetError):
    """Provider call failed (HTTP/transport/invalid response)."""


class LlmResponse:
    """Validated model response plus usage/cost metadata."""

    __slots__ = ("content", "model", "tokens_in", "tokens_out", "cost_est")

    def __init__(
        self,
        *,
        content: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cost_est: str | None,
    ) -> None:
        self.content = content
        self.model = model
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.cost_est = cost_est


def _format_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _decimal_text(value: Any) -> str | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return _format_decimal(number)


class LlmBudget:
    """The ONLY place model provider calls happen; logs every call."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._conn = conn
        self._settings = settings
        self._client = client
        self._timeout = timeout

    def _log_call(
        self,
        task: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cost_est: str | None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO llm_calls (task, model, tokens_in, tokens_out, cost_est, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                task,
                model,
                int(tokens_in),
                int(tokens_out),
                cost_est,
                datetime.now(UTC).isoformat(timespec="seconds"),
            ),
        )
        # Cost ledger is durable immediately even if the caller later fails.
        self._conn.commit()

    def _cost_est(
        self, usage: dict[str, Any], tokens_in: int, tokens_out: int
    ) -> str | None:
        raw_cost = usage.get("cost")
        if raw_cost is None:
            raw_cost = usage.get("total_cost")
        if raw_cost is not None:
            text = _decimal_text(raw_cost)
            if text is not None:
                return text
        price_in = self._settings.llm_price_input_per_mtok
        price_out = self._settings.llm_price_output_per_mtok
        try:
            if price_in is None or price_out is None:
                return None
            inp = Decimal(str(price_in).strip())
            outp = Decimal(str(price_out).strip())
            if not inp.is_finite() or not outp.is_finite():
                return None
            cost = (
                Decimal(tokens_in) / Decimal(1_000_000) * inp
                + Decimal(tokens_out) / Decimal(1_000_000) * outp
            )
            return _format_decimal(cost)
        except (InvalidOperation, ValueError):
            return None

    def chat(
        self,
        *,
        task: str,
        model: str,
        messages: list[dict[str, str]],
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LlmResponse:
        """Call the configured provider and durably log the cost row.

        Contract: callers must not have an open DB transaction when calling
        ``chat`` — the ledger row is committed immediately so spend survives a
        later failure. Pending work must be committed before the call.
        """
        if self._conn.in_transaction:
            raise LlmBudgetError(
                "LlmBudget.chat requires no open DB transaction; commit pending work first"
            )
        base_url = (self._settings.llm_base_url or "").strip().rstrip("/")
        api_key = (self._settings.llm_api_key or "").strip()
        if not base_url or not api_key or not model:
            raise LlmNotConfiguredError(
                f"LLM not configured for task {task!r}: need LLM_BASE_URL, "
                "LLM_API_KEY and a per-task model"
            )
        url = f"{base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            if self._client is None:
                with httpx.Client(timeout=self._timeout) as http:
                    response = http.post(url, json=payload, headers=headers)
            else:
                response = self._client.post(url, json=payload, headers=headers)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            self._log_call(task, model, 0, 0, None)
            raise LlmCallError(
                f"LLM request failed for task {task!r}: {type(exc).__name__}"
            ) from None
        if response.status_code != 200:
            self._log_call(task, model, 0, 0, None)
            raise LlmCallError(
                f"LLM returned HTTP {response.status_code} for task {task!r}"
            )
        try:
            data = response.json()
        except ValueError:
            self._log_call(task, model, 0, 0, None)
            raise LlmCallError(
                f"LLM returned non-JSON response for task {task!r}"
            ) from None
        if not isinstance(data, dict):
            self._log_call(task, model, 0, 0, None)
            raise LlmCallError(
                f"LLM returned invalid response shape for task {task!r}"
            ) from None
        response_model = str(data.get("model") or model)
        # Parse usage/cost before content validation so malformed 200 replies
        # (e.g. tool-call/null content) still record billed tokens.
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        try:
            tokens_in = int(usage.get("prompt_tokens", 0) or 0)
            tokens_out = int(usage.get("completion_tokens", 0) or 0)
        except (TypeError, ValueError):
            tokens_in, tokens_out = 0, 0
        cost_est = self._cost_est(usage, tokens_in, tokens_out)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = None
        if not isinstance(content, str) or not content.strip():
            self._log_call(task, response_model, tokens_in, tokens_out, cost_est)
            raise LlmCallError(
                f"LLM returned invalid response shape for task {task!r}"
            )
        self._log_call(task, response_model, tokens_in, tokens_out, cost_est)
        return LlmResponse(
            content=content,
            model=response_model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_est=cost_est,
        )
