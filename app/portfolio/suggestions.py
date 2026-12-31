"""Deterministic suggestion/screening engine (Phase 3.6, #33).

Investor-approved v1 scope: deterministic review-candidate-only engine. No
LLM, no network, no randomness. Emits screening notes with rationale +
downside and explicit evaluation reasons for everything not surfaced.
Placement notes are conditional and never compute contribution-limit room;
OKI is never proposed. Selling/buying P/L thresholds are deliberately absent.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.synthesis import (
    SYNTHESIS_PROMPT_VERSION,
    SynthesisConfigError,
    resolve_watchlist,
)
from app.portfolio.pl import compute_pl_report

WARSAW = ZoneInfo("Europe/Warsaw")
SCHEMA_VERSION = 1
ENGINE_VERSION = "1.0"
DISCLAIMER_KEY = "screening_not_advice"
CONCENTRATION_THRESHOLD = Decimal("0.35")
CURRENCY_THRESHOLD = Decimal("0.50")
MIN_WARNING_COVERAGE = Decimal("0.80")
SYNTHESIS_MAX_AGE_DAYS = 3
FX_FRESHNESS_DAYS = 4
MAX_TOTAL_ITEMS = 5
MAX_WATCHLIST_ITEMS = 3
COOLDOWN_DAYS = 7

RULE_DATA_BLOCKER = "DATA_INTEGRITY_BLOCKER"
RULE_PLACEMENT_PRECONDITION = "PLACEMENT_PRECONDITION_UNASSIGNED_TIER"
RULE_CONCENTRATION = "CONCENTRATION_SINGLE_TICKER"
RULE_CURRENCY = "CURRENCY_EXPOSURE"
RULE_TIER_MISMATCH = "TIER_INSTRUMENT_MISMATCH"
RULE_BOND_SAVINGS = "BOND_ILLIQUIDITY_SAVINGS"
RULE_COVERAGE = "COVERAGE_INCOMPLETE"
RULE_PLACEMENT = "PLACEMENT_NOTE"
RULE_WATCHLIST = "WATCHLIST_REVIEW_CANDIDATE"

DISCLAIMER = {
    "en": "For review — not a recommendation. Not investment or tax advice.",
    "pl": "Do przeglądu — to nie jest rekomendacja. To nie porada inwestycyjna ani podatkowa.",
}

_PRICE_BLOCK_ISSUES = {"stale_price", "prior_close"}
_FX_BLOCK_ISSUES = {"fx_missing", "fx_stale", "fx_date_missing"}
_DATA_BLOCK_ISSUES = {
    "cost_conflict",
    "cost_currency_unknown",
    "currency_conflict",
    "source_conflict",
    "unsupported_base_currency",
    "myfund_valuation_conflict",
    "myfund_valuation_ambiguous",
    "invalid_as_of",
    "invalid_price",
    "missing_units",
}
_BLOCKER_DISPLAY = {
    "cost_conflict": ("conflicting cost basis", "sprzeczny koszt nabycia"),
    "cost_currency_unknown": ("unknown cost currency", "nieustalona waluta kosztu"),
    "currency_conflict": ("conflicting currency", "sprzeczna waluta"),
    "source_conflict": ("GPW/myfund price difference", "różnica ceny GPW i myfund"),
    "unsupported_base_currency": (
        "unsupported base currency",
        "nieobsługiwana waluta bazowa",
    ),
    "myfund_valuation_conflict": (
        "conflicting myfund valuation",
        "sprzeczna wycena myfund",
    ),
    "myfund_valuation_ambiguous": (
        "ambiguous myfund valuation",
        "niejednoznaczna wycena myfund",
    ),
    "negative_units": ("negative units", "ujemna liczba jednostek"),
    "invalid_as_of": ("invalid snapshot date", "niepoprawna data migawki"),
    "invalid_price": ("invalid price", "niepoprawna cena"),
    "missing_units": ("missing units", "brak liczby jednostek"),
    "cost_missing": ("missing cost basis", "brak kosztu nabycia"),
    "cost_non_positive": ("invalid cost basis", "niepoprawny koszt nabycia"),
    "avg_cost_non_positive": ("invalid average cost", "niepoprawny koszt średni"),
    "zero_units": ("zero units", "zerowa liczba jednostek"),
    "stale_price": ("stale price", "nieaktualna cena"),
    "prior_close": ("prior GPW close", "ostatnie zamknięcie GPW"),
    "fx_missing": ("missing FX rate", "brak kursu FX"),
    "fx_stale": ("stale FX rate", "nieaktualny kurs FX"),
    "fx_date_missing": ("missing FX date", "brak daty FX"),
    "snapshot_stale": ("stale snapshot", "nieaktualna migawka"),
    "price_missing": ("missing price", "brak ceny"),
}


def _dec_s(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _ratio_s(value: Decimal | None) -> str | None:
    if value is None:
        return None
    q = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    normalized = q.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _pct_text(share: str | None) -> str:
    if share is None:
        return "—"
    number = Decimal(share) * Decimal(100)
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _item_id(rule_id: str, subject_key: str, as_of: str) -> str:
    raw = f"{rule_id}|{subject_key}|{as_of}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _make_item(
    *,
    rule_id: str,
    subject_key: str,
    kind: str,
    severity: str,
    priority: int,
    subject: dict[str, Any],
    title_en: str,
    title_pl: str,
    rationale_en: str,
    rationale_pl: str,
    downside_en: str,
    downside_pl: str,
    limitations: Sequence[str],
    evidence: dict[str, Any],
    freshness: dict[str, Any],
    as_of: str,
) -> dict[str, Any]:
    return {
        "id": _item_id(rule_id, subject_key, as_of),
        "rule_id": rule_id,
        "subject_key": subject_key,
        "kind": kind,
        "severity": severity,
        "priority": priority,
        "subject": subject,
        "title": {"en": title_en, "pl": title_pl},
        "rationale": {"en": rationale_en, "pl": rationale_pl},
        "downside": {"en": downside_en, "pl": downside_pl},
        "limitations": list(limitations),
        "evidence": evidence,
        "freshness": freshness,
        "disclaimer_key": DISCLAIMER_KEY,
    }


def _subject_from_position(position: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticker": position.get("ticker"),
        "portfolio_id": position.get("portfolio_id"),
        "tier_bucket": position.get("tier_bucket"),
        "instrument_kind": position.get("instrument_kind"),
        "currency": position.get("currency"),
    }


def _freshness_from_position(
    position: dict[str, Any], snapshot_date: str | None
) -> dict[str, Any]:
    return {
        "snapshot_date": position.get("as_of") or snapshot_date,
        "price_date": position.get("price_date"),
        "fx_date": position.get("fx_date"),
    }


def _position_reason(position: dict[str, Any], wallet_reason: str | None) -> str | None:
    """Return a gating reason code, or None when the position is eligible."""
    issues = set(position.get("issues") or [])
    if wallet_reason is not None:
        return wallet_reason
    if "snapshot_stale" in issues:
        return "snapshot_stale"
    if "negative_units" in issues:
        return "negative_units"
    if "zero_units" in issues:
        return "zero_units"
    if issues & _PRICE_BLOCK_ISSUES:
        return "price_stale"
    if issues & _FX_BLOCK_ISSUES:
        return "fx_stale" if "fx_stale" in issues else "fx_missing"
    for code in (
        "cost_conflict",
        "cost_currency_unknown",
        "currency_conflict",
        "source_conflict",
        "unsupported_base_currency",
        "myfund_valuation_conflict",
        "myfund_valuation_ambiguous",
        "invalid_as_of",
        "invalid_price",
        "missing_units",
    ):
        if code in issues:
            return code
    return None


def _issue_codes(position: dict[str, Any]) -> list[str]:
    return sorted(set(position.get("issues") or []))


def _translate_issue(code: str, language: str) -> str:
    pair = _BLOCKER_DISPLAY.get(code)
    if pair:
        return pair[0] if language == "en" else pair[1]
    return code


def _position_blocker_item(
    position: dict[str, Any], *, codes: list[str], as_of: str
) -> dict[str, Any]:
    ticker = str(position.get("ticker") or "?")
    portfolio_id = position.get("portfolio_id")
    subject_key = f"{portfolio_id}:{ticker}:blocker"
    codes_text_en = ", ".join(_translate_issue(code, "en") for code in codes)
    codes_text_pl = ", ".join(_translate_issue(code, "pl") for code in codes)
    return _make_item(
        rule_id=RULE_DATA_BLOCKER,
        subject_key=subject_key,
        kind="data_blocker",
        severity="blocker",
        priority=0,
        subject=_subject_from_position(position),
        title_en=f"Verify position data: {ticker}",
        title_pl=f"Zweryfikuj dane pozycji: {ticker}",
        rationale_en=(
            f"Position withheld from suggestions and warnings because of: {codes_text_en}. "
            f"Position data as of {position.get('as_of') or as_of}."
        ),
        rationale_pl=(
            f"Pozycja wyłączona z sugestii i ostrzeżeń z powodu: {codes_text_pl}. "
            f"Dane pozycji na {position.get('as_of') or as_of}."
        ),
        downside_en=(
            "Incomplete or conflicting position data may misstate value and P/L; "
            "verify the position with your broker before relying on it."
        ),
        downside_pl=(
            "Niepełne lub sprzeczne dane pozycji mogą zniekształcać wartość i P/L; "
            "zweryfikuj pozycję u brokera, zanim oprzesz na niej decyzje."
        ),
        limitations=codes,
        evidence={
            "basis": "issue_codes",
            "value": ",".join(codes),
            "as_of": position.get("as_of") or as_of,
        },
        freshness=_freshness_from_position(position, as_of),
        as_of=as_of,
    )


def _wallet_blocker_item(
    position: dict[str, Any], *, reason: str, as_of: str
) -> dict[str, Any]:
    portfolio_id = position.get("portfolio_id")
    wallet = str(position.get("wallet_name") or f"wallet {portfolio_id}")
    subject_key = f"wallet:{portfolio_id}:blocker"
    return _make_item(
        rule_id=RULE_DATA_BLOCKER,
        subject_key=subject_key,
        kind="data_blocker",
        severity="blocker",
        priority=0,
        subject={
            "ticker": None,
            "portfolio_id": portfolio_id,
            "tier_bucket": position.get("tier_bucket"),
            "instrument_kind": None,
            "currency": None,
        },
        title_en=f"Verify position data: wallet {wallet}",
        title_pl=f"Zweryfikuj dane pozycji: portfel {wallet}",
        rationale_en=(
            f"Wallet withheld from suggestions and warnings because of: "
            f"{_translate_issue(reason, 'en')}. Other wallets are evaluated separately."
        ),
        rationale_pl=(
            f"Portfel wyłączony z sugestii i ostrzeżeń z powodu: "
            f"{_translate_issue(reason, 'pl')}. Inne portfele są oceniane osobno."
        ),
        downside_en=(
            "Filtered wallet data may misstate positions; verify the wallet data "
            "with your broker before relying on it."
        ),
        downside_pl=(
            "Przefiltrowane dane portfela mogą zniekształcać pozycje; zweryfikuj "
            "dane portfela u brokera, zanim oprzesz na nich decyzje."
        ),
        limitations=[reason],
        evidence={
            "basis": "issue_codes",
            "value": reason,
            "as_of": position.get("as_of") or as_of,
        },
        freshness=_freshness_from_position(position, as_of),
        as_of=as_of,
    )


def _placement_precondition_item(
    unassigned_count: int | None, *, as_of: str
) -> dict[str, Any]:
    if unassigned_count is None:
        rationale_en = (
            "No owner-assigned wallet tier is set for this placement query. "
            "Wallet names are not used to infer tiers."
        )
        rationale_pl = (
            "Dla tego zapytania o rozmieszczenie nie przypisano przedziału portfela. "
            "Nazwy portfeli nie służą do zgadywania przedziałów."
        )
        evidence_value = "unassigned"
    else:
        rationale_en = (
            f"{unassigned_count} position(s) are in wallets without an owner-assigned "
            "tier. Wallet names are not used to infer tiers."
        )
        rationale_pl = (
            f"{unassigned_count} pozycji znajduje się w portfelach bez przedziału "
            "przypisanego przez właściciela. Nazwy portfeli nie służą do zgadywania "
            "przedziałów."
        )
        evidence_value = str(unassigned_count)
    return _make_item(
        rule_id=RULE_PLACEMENT_PRECONDITION,
        subject_key="placement:unassigned",
        kind="placement_note",
        severity="caution",
        priority=1,
        subject={
            "ticker": None,
            "portfolio_id": None,
            "tier_bucket": "unassigned",
            "instrument_kind": None,
            "currency": None,
        },
        title_en="Assign wallet tier to receive placement guidance",
        title_pl="Przypisz przedział portfela, aby otrzymać wskazówki rozmieszczenia",
        rationale_en=rationale_en,
        rationale_pl=rationale_pl,
        downside_en=(
            "Without an owner-assigned tier, placement notes and tier-specific "
            "warnings are unavailable."
        ),
        downside_pl=(
            "Bez przedziału przypisanego przez właściciela wskazówki rozmieszczenia "
            "i ostrzeżenia dla przedziału są niedostępne."
        ),
        limitations=["tier_owner_assigned", "wallet_names_not_used"],
        evidence={
            "basis": "unassigned_positions",
            "value": evidence_value,
            "as_of": as_of,
        },
        freshness={"snapshot_date": as_of, "price_date": None, "fx_date": None},
        as_of=as_of,
    )


def evaluate_placement(
    *,
    tier: str | None,
    instrument_kind: str,
    horizon_months: int | None = None,
    wrapper: str | None = None,
    currency: str = "PLN",
    ticker: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build one conditional placement note (never an order or room math)."""
    now = now or datetime.now(UTC)
    as_of = now.astimezone(WARSAW).date().isoformat()
    if tier not in {"long", "savings"}:
        item = _placement_precondition_item(None, as_of=as_of)
        if ticker:
            item["subject"]["ticker"] = ticker
        return item
    norm_wrapper = (wrapper or "").strip().lower()
    wrapper_omitted = norm_wrapper in {"", "omitted", "none", "default"}
    subject_key = (
        f"placement:{tier}:{instrument_kind}:{norm_wrapper or 'omitted'}:"
        f"{horizon_months if horizon_months is not None else 'unstated'}:"
        f"{ticker or 'generic'}"
    )
    limitations = [
        "no_risk_profile",
        "no_cash_balance",
        "contribution_room_not_tracked",
        "wrapper_tax_treatment_not_modelled",
        "oki_not_tracked",
        "screening_only",
    ]
    rationale_parts_en: list[str] = []
    rationale_parts_pl: list[str] = []
    if instrument_kind in {"stock", "etf"}:
        if tier == "savings":
            limitations.append("tier_instrument_mismatch")
            rationale_parts_en.append(
                "Tier–instrument mismatch: equity/ETF in savings tier (3–12 months)."
            )
            rationale_parts_pl.append(
                "Niezgodność przedziału i instrumentu: akcje/ETF w przedziale "
                "oszczędności (3–12 mies.)."
            )
            rationale_parts_en.append(
                "Equities/ETFs are long-term instruments; the savings tier is a "
                "3–12 month slot, so long-term wrapper candidates are not proposed here."
            )
            rationale_parts_pl.append(
                "Akcje/ETF to instrumenty długoterminowe; przedział oszczędności "
                "obejmuje 3–12 miesięcy, więc kandydaci na konta długoterminowe nie "
                "są tu proponowani."
            )
        elif horizon_months is None:
            rationale_parts_en.append(
                "Equities/ETFs are long-term instruments. Horizon is not on file: "
                "if horizon ≥ 60 months, long-term tier wrapper candidates are IKE/IKZE."
            )
            rationale_parts_pl.append(
                "Akcje/ETF to instrumenty długoterminowe. Horyzont nie jest zapisany: "
                "przy horyzoncie ≥ 60 miesięcy kandydatami na konta długoterminowe "
                "są IKE/IKZE."
            )
        elif horizon_months >= 60:
            rationale_parts_en.append(
                "Equities/ETFs are long-term instruments; with the stated horizon of "
                "at least 60 months, long-term tier wrapper candidates are IKE/IKZE."
            )
            rationale_parts_pl.append(
                "Akcje/ETF to instrumenty długoterminowe; przy podanym horyzoncie co "
                "najmniej 60 miesięcy kandydatami na konta długoterminowe są IKE/IKZE."
            )
        elif 3 <= horizon_months <= 12:
            rationale_parts_en.append(
                f"Stated horizon is {horizon_months} months, which fits the savings "
                "tier horizon; equities/ETFs remain long-term instruments."
            )
            rationale_parts_pl.append(
                f"Podany horyzont to {horizon_months} miesięcy, co pasuje do "
                "przedziału oszczędności; akcje/ETF pozostają instrumentami "
                "długoterminowymi."
            )
        else:
            rationale_parts_en.append(
                f"Stated horizon is {horizon_months} months, which is neither the "
                "3–12 month savings slot nor the ≥ 60 month long-term horizon; verify "
                "before choosing a tier."
            )
            rationale_parts_pl.append(
                f"Podany horyzont to {horizon_months} miesięcy — to ani przedział "
                "oszczędności 3–12 miesięcy, ani horyzont długoterminowy ≥ 60 "
                "miesięcy; zweryfikuj przed wyborem przedziału."
            )
    elif instrument_kind == "bond":
        limitations.append("bond_terms_not_mapped")
        rationale_parts_en.append(
            "Bond type, maturity and early-redemption terms are not mapped in the "
            "snapshot; tenor-based wrapper assignment is not provided. Verify tenor "
            "and early-redemption terms — retail bonds held to maturity may not be "
            "redeemable early without conditions."
        )
        rationale_parts_pl.append(
            "Typ obligacji, termin zapadalności i warunki wcześniejszego wykupu nie "
            "są odwzorowane w migawce; przypisanie konta na podstawie terminu nie "
            "jest dostarczane. Zweryfikuj termin i warunki wcześniejszego wykupu — "
            "obligacje detaliczne trzymane do zapadalności mogą nie być wykupywane "
            "wcześniej bez warunków."
        )
    else:
        rationale_parts_en.append(
            "Instrument type is not mapped; verify instrument terms before deciding "
            "on placement."
        )
        rationale_parts_pl.append(
            "Typ instrumentu nie jest odwzorowany; zweryfikuj warunki instrumentu "
            "przed wyborem rozmieszczenia."
        )

    if wrapper_omitted:
        rationale_parts_en.append(
            "No wrapper specified: a regular taxable purchase is the default; "
            "wrapper tax treatment is not modelled — verify with a tax advisor."
        )
        rationale_parts_pl.append(
            "Nie wskazano konta: domyślnym wyborem jest zwykły zakup na rachunek "
            "opodatkowany; traktowanie podatkowe kont nie jest modelowane — "
            "zweryfikuj z doradcą podatkowym."
        )
    elif norm_wrapper == "oki":
        limitations.append("oki_not_proposed")
        rationale_parts_en.append("OKI is not proposed.")
        rationale_parts_pl.append("OKI nie jest proponowane.")
    elif norm_wrapper in {"ike", "ikze"}:
        rationale_parts_en.append(
            f"Wrapper specified: {norm_wrapper.upper()}; wrapper conditions and "
            "used contribution room are not tracked — verify before contributing."
        )
        rationale_parts_pl.append(
            f"Wskazano konto: {norm_wrapper.upper()}; warunki konta i wykorzystany "
            "limit wpłat nie są śledzone — zweryfikuj przed wpłatą."
        )
    else:
        rationale_parts_en.append(
            "Wrapper was not recognized; verify wrapper rules and tax treatment."
        )
        rationale_parts_pl.append(
            "Nie rozpoznano konta; zweryfikuj zasady konta i traktowanie podatkowe."
        )

    rationale_parts_en.append(
        "2026 statutory caps: IKE 28,260 PLN / IKZE 11,304 PLN (16,956 PLN JDG); "
        "used contribution room is not tracked — verify before contributing."
    )
    rationale_parts_pl.append(
        "Limity ustawowe 2026: IKE 28 260 PLN / IKZE 11 304 PLN (16 956 PLN JDG); "
        "wykorzystany limit wpłat nie jest śledzony — zweryfikuj przed wpłatą."
    )
    rationale_parts_en.append(
        "OKI launches 2027-01-01 and is not yet tracked."
    )
    rationale_parts_pl.append(
        "OKI startuje 2027-01-01 i nie jest jeszcze śledzone."
    )

    instrument_labels_en = {
        "stock": "equity",
        "etf": "ETF",
        "bond": "bond",
        "other": "instrument",
    }
    instrument_labels_pl = {
        "stock": "akcje",
        "etf": "ETF",
        "bond": "obligacje",
        "other": "instrument",
    }
    tier_labels_en = {"long": "long-term", "savings": "savings"}
    tier_labels_pl = {"long": "długoterminowym", "savings": "oszczędnościowym"}
    return _make_item(
        rule_id=RULE_PLACEMENT,
        subject_key=subject_key,
        kind="placement_note",
        severity="caution" if tier == "savings" and instrument_kind in {"stock", "etf"} else "info",
        priority=4,
        subject={
            "ticker": ticker,
            "portfolio_id": None,
            "tier_bucket": tier,
            "instrument_kind": instrument_kind,
            "currency": currency,
        },
        title_en=(
            f"Placement note: {instrument_labels_en.get(instrument_kind, instrument_kind)} "
            f"in {tier_labels_en.get(tier, tier)} tier"
        ),
        title_pl=(
            f"Wskazówka rozmieszczenia: {instrument_labels_pl.get(instrument_kind, instrument_kind)} "
            f"w przedziale {tier_labels_pl.get(tier, tier)}"
        ),
        rationale_en=" ".join(rationale_parts_en),
        rationale_pl=" ".join(rationale_parts_pl),
        downside_en=(
            "Screening note only; no risk profile, cash balance, or contribution "
            "ledger is on file. Fees, taxes, FX and wrapper conditions are not "
            "modelled. Not investment or tax advice."
        ),
        downside_pl=(
            "To tylko notatka przeglądowa; brak profilu ryzyka, salda gotówki i "
            "historii wpłat. Opłaty, podatki, FX i warunki kont nie są modelowane. "
            "To nie porada inwestycyjna ani podatkowa."
        ),
        limitations=limitations,
        evidence={
            "basis": "placement_rule",
            "tier": tier,
            "instrument_kind": instrument_kind,
            "horizon_months": horizon_months,
            "wrapper": norm_wrapper or None,
            "as_of": as_of,
        },
        freshness={"snapshot_date": None, "price_date": None, "fx_date": None},
        as_of=as_of,
    )


def _warning_caveats(positions: Iterable[dict[str, Any]]) -> list[str]:
    caveats: list[str] = []
    for position in positions:
        issues = set(position.get("issues") or [])
        currency = position.get("currency")
        if currency and currency != "PLN" and "fx_caveat" not in caveats:
            caveats.append("fx_caveat")
        if position.get("instrument_kind") == "bond" or "valuation_change" == position.get(
            "valuation_kind"
        ):
            if "bond_valuation_change" not in caveats:
                caveats.append("bond_valuation_change")
        if "source_conflict" in issues and "source_conflict" not in caveats:
            caveats.append("source_conflict")
    return caveats


def _concentration_item(
    ticker: str,
    group: list[dict[str, Any]],
    total_value: Decimal,
    as_of: str,
) -> dict[str, Any]:
    value = sum((Decimal(p["value_pln"]) for p in group), Decimal(0))
    share = value / total_value if total_value > 0 else Decimal(0)
    tiers = {p.get("tier_bucket") for p in group}
    currencies = {p.get("currency") for p in group}
    portfolio_ids = {p.get("portfolio_id") for p in group}
    first = group[0]
    limitations = ["covered_value_basis", "no_risk_profile", "tier_owner_assigned"]
    limitations.extend(_warning_caveats(group))
    subject = {
        "ticker": ticker,
        "portfolio_id": next(iter(portfolio_ids)) if len(portfolio_ids) == 1 else None,
        "tier_bucket": next(iter(tiers)) if len(tiers) == 1 else "mixed",
        "instrument_kind": first.get("instrument_kind"),
        "currency": next(iter(currencies)) if len(currencies) == 1 else "mixed",
    }
    snapshot_dates = [str(p.get("as_of")) for p in group if p.get("as_of")]
    return _make_item(
        rule_id=RULE_CONCENTRATION,
        subject_key=f"ticker:{ticker.upper()}",
        kind="risk_warning",
        severity="caution",
        priority=2,
        subject=subject,
        title_en=f"Concentration review: {ticker}",
        title_pl=f"Do przeglądu koncentracja: {ticker}",
        rationale_en=(
            f"{ticker} is {_pct_text(_ratio_s(share))} of covered portfolio value "
            f"as of {as_of} (threshold {CONCENTRATION_THRESHOLD * 100:.0f}%). "
            f"Covered value basis {_dec_s(value)} PLN."
        ),
        rationale_pl=(
            f"{ticker} stanowi {_pct_text(_ratio_s(share))} wartości pokrytego "
            f"portfela na {as_of} (próg {CONCENTRATION_THRESHOLD * 100:.0f}%). "
            f"Podstawa: pokryta wartość {_dec_s(value)} PLN."
        ),
        downside_en=(
            "Concentration risk: a large single-position share can amplify losses. "
            "Reviewing or changing the position may involve fees or taxes; realized "
            "P/L is not available (no transaction ledger). Not investment or tax advice."
        ),
        downside_pl=(
            "Ryzyko koncentracji: duży udział jednej pozycji może wzmacniać straty. "
            "Zmiana pozycji może wiązać się z opłatami lub podatkami; zrealizowany "
            "P/L jest niedostępny (brak historii transakcji). To nie porada "
            "inwestycyjna ani podatkowa."
        ),
        limitations=limitations,
        evidence={
            "basis": "covered_value_pln",
            "value": _dec_s(value),
            "share": _ratio_s(share),
            "covered_total_pln": _dec_s(total_value),
            "as_of": as_of,
            "positions": len(group),
        },
        freshness={
            "snapshot_date": max(snapshot_dates) if snapshot_dates else as_of,
            "price_date": max(
                (str(p.get("price_date")) for p in group if p.get("price_date")),
                default=None,
            ),
            "fx_date": max(
                (str(p.get("fx_date")) for p in group if p.get("fx_date")),
                default=None,
            ),
        },
        as_of=as_of,
    )


def _currency_item(
    currency: str,
    group: list[dict[str, Any]],
    total_value: Decimal,
    as_of: str,
) -> dict[str, Any]:
    value = sum((Decimal(p["value_pln"]) for p in group), Decimal(0))
    share = value / total_value if total_value > 0 else Decimal(0)
    limitations = ["covered_value_basis", "no_risk_profile", "fx_caveat"]
    limitations.extend(
        caveat for caveat in _warning_caveats(group) if caveat not in limitations
    )
    return _make_item(
        rule_id=RULE_CURRENCY,
        subject_key=f"currency:{currency}",
        kind="risk_warning",
        severity="caution",
        priority=2,
        subject={
            "ticker": None,
            "portfolio_id": None,
            "tier_bucket": "portfolio",
            "instrument_kind": "fx",
            "currency": currency,
        },
        title_en=f"Currency exposure review: {currency}",
        title_pl=f"Do przeglądu ekspozycja walutowa: {currency}",
        rationale_en=(
            f"Non-PLN exposure in {currency} is {_pct_text(_ratio_s(share))} of "
            f"covered portfolio value as of {as_of} (threshold "
            f"{CURRENCY_THRESHOLD * 100:.0f}%). Covered value basis {_dec_s(value)} "
            f"PLN; FX at NBP date stated in freshness."
        ),
        rationale_pl=(
            f"Ekspozycja poza PLN w {currency} to {_pct_text(_ratio_s(share))} "
            f"wartości pokrytego portfela na {as_of} (próg "
            f"{CURRENCY_THRESHOLD * 100:.0f}%). Podstawa: pokryta wartość "
            f"{_dec_s(value)} PLN; kurs FX NBP z daty w polu świeżości."
        ),
        downside_en=(
            "FX risk is two-sided: PLN moves can increase or decrease PLN value. "
            "FX at cost is not available; true PLN total return is not computable "
            "without a transaction ledger. Not investment or tax advice."
        ),
        downside_pl=(
            "Ryzyko walutowe działa w obie strony: ruchy PLN mogą zwiększać lub "
            "zmniejszać wartość w PLN. Kurs FX z dnia nabycia jest niedostępny; "
            "prawdziwy całkowity zwrot w PLN nie jest obliczalny bez historii "
            "transakcji. To nie porada inwestycyjna ani podatkowa."
        ),
        limitations=limitations,
        evidence={
            "basis": "covered_value_pln",
            "value": _dec_s(value),
            "share": _ratio_s(share),
            "covered_total_pln": _dec_s(total_value),
            "as_of": as_of,
            "positions": len(group),
        },
        freshness={
            "snapshot_date": max(
                (str(p.get("as_of")) for p in group if p.get("as_of")),
                default=as_of,
            ),
            "price_date": max(
                (str(p.get("price_date")) for p in group if p.get("price_date")),
                default=None,
            ),
            "fx_date": max(
                (str(p.get("fx_date")) for p in group if p.get("fx_date")),
                default=None,
            ),
        },
        as_of=as_of,
    )


def _tier_mismatch_item(position: dict[str, Any], as_of: str) -> dict[str, Any]:
    ticker = str(position["ticker"])
    limitations = ["tier_instrument_mismatch", "tier_owner_assigned"]
    limitations.extend(_warning_caveats([position]))
    return _make_item(
        rule_id=RULE_TIER_MISMATCH,
        subject_key=f"{position['portfolio_id']}:{ticker}:tier",
        kind="risk_warning",
        severity="caution",
        priority=2,
        subject=_subject_from_position(position),
        title_en=f"Placement review: {ticker} in savings tier",
        title_pl=f"Do przeglądu rozmieszczenie: {ticker} w przedziale oszczędności",
        rationale_en=(
            f"Equity/ETF instrument in owner-assigned savings tier (3–12 months) "
            f"as of {position.get('as_of') or as_of}."
        ),
        rationale_pl=(
            f"Instrument akcyjny/ETF w przedziale oszczędności (3–12 mies.) "
            f"przypisanym przez właściciela na {position.get('as_of') or as_of}."
        ),
        downside_en=(
            "Savings horizon may not match equity volatility. Review tier assignment "
            "and instrument fit; fees or taxes may apply if you act. Not investment "
            "or tax advice."
        ),
        downside_pl=(
            "Horyzont oszczędności może nie pasować do zmienności akcji. Sprawdź "
            "przypisanie przedziału i dopasowanie instrumentu; działanie może wiązać "
            "się z opłatami lub podatkami. To nie porada inwestycyjna ani podatkowa."
        ),
        limitations=limitations,
        evidence={
            "basis": "value_pln",
            "value": position.get("value_pln"),
            "tier": position.get("tier_bucket"),
            "instrument_kind": position.get("instrument_kind"),
            "as_of": position.get("as_of") or as_of,
        },
        freshness=_freshness_from_position(position, as_of),
        as_of=as_of,
    )


def _bond_savings_item(position: dict[str, Any], as_of: str) -> dict[str, Any]:
    ticker = str(position["ticker"])
    return _make_item(
        rule_id=RULE_BOND_SAVINGS,
        subject_key=f"{position['portfolio_id']}:{ticker}:bond",
        kind="risk_warning",
        severity="info",
        priority=2,
        subject=_subject_from_position(position),
        title_en=f"Bond liquidity note: {ticker} in savings tier",
        title_pl=f"Notatka o płynności obligacji: {ticker} w przedziale oszczędności",
        rationale_en=(
            "Bond provider valuation is a valuation change (accrual/carry), not "
            "capital appreciation. Early-redemption terms are not mapped in data."
        ),
        rationale_pl=(
            "Wycena obligacji od brokera to zmiana wyceny (naliczanie/dyskonowanie), "
            "a nie wzrost kapitału. Warunki wcześniejszego wykupu nie są odwzorowane "
            "w danych."
        ),
        downside_en=(
            "Liquidity and redemption terms are not modelled in the snapshot; verify "
            "the bond terms before relying on this valuation. Not investment or tax "
            "advice."
        ),
        downside_pl=(
            "Warunki płynności i wykupu nie są modelowane w migawce; zweryfikuj "
            "warunki obligacji, zanim oprzesz się na tej wycenie. To nie porada "
            "inwestycyjna ani podatkowa."
        ),
        limitations=["bond_valuation_change", "bond_terms_not_modelled"],
        evidence={
            "basis": "value_pln",
            "value": position.get("value_pln"),
            "valuation_kind": position.get("valuation_kind"),
            "as_of": position.get("as_of") or as_of,
        },
        freshness=_freshness_from_position(position, as_of),
        as_of=as_of,
    )


def _coverage_item(
    excluded_positions: list[dict[str, Any]], positions_total: int, as_of: str
) -> dict[str, Any]:
    tickers = sorted({str(p.get("ticker")) for p in excluded_positions})
    codes = sorted(
        {code for p in excluded_positions for code in (p.get("issues") or [])}
    )
    tickers_text = ", ".join(tickers[:8]) + ("…" if len(tickers) > 8 else "")
    codes_text_en = ", ".join(_translate_issue(code, "en") for code in codes) if codes else "incomplete"
    codes_text_pl = ", ".join(_translate_issue(code, "pl") for code in codes) if codes else "niepełne"
    return _make_item(
        rule_id=RULE_COVERAGE,
        subject_key="coverage",
        kind="risk_warning",
        severity="caution",
        priority=2,
        subject={
            "ticker": None,
            "portfolio_id": None,
            "tier_bucket": "portfolio",
            "instrument_kind": None,
            "currency": None,
        },
        title_en=f"P/L coverage incomplete: {len(excluded_positions)} of {positions_total} positions",
        title_pl=(
            f"Pokrycie P/L niepełne: {len(excluded_positions)} z {positions_total} pozycji"
        ),
        rationale_en=(
            f"Covered subtotals exclude positions: {tickers_text or 'unknown'}. "
            f"Reasons: {codes_text_en}. Covered view is partial; excluded positions are "
            f"listed in the P/L section. Snapshot date {as_of}."
        ),
        rationale_pl=(
            f"Pokryte sumy wyłączają pozycje: {tickers_text or 'nieznane'}. "
            f"Powody: {codes_text_pl}. Widok pokryty jest częściowy; wyłączone "
            f"pozycje wymieniono w sekcji P/L. Data migawki {as_of}."
        ),
        downside_en=(
            "Partial data can misstate portfolio value or P/L; do not treat covered "
            "subtotals as the whole portfolio. Not investment or tax advice."
        ),
        downside_pl=(
            "Częściowe dane mogą zniekształcać wartość portfela lub P/L; nie traktuj "
            "pokrytych sum jako całego portfela. To nie porada inwestycyjna ani "
            "podatkowa."
        ),
        limitations=["coverage_incomplete"] + codes,
        evidence={
            "basis": "coverage",
            "excluded_positions": len(excluded_positions),
            "positions_total": positions_total,
            "issues": codes,
            "as_of": as_of,
        },
        freshness={"snapshot_date": as_of, "price_date": None, "fx_date": None},
        as_of=as_of,
    )


def _watchlist_candidate_item(
    entry: dict[str, Any],
    synthesis: dict[str, Any],
    *,
    held_share: str | None,
    as_of: str,
    run_date: date,
) -> dict[str, Any]:
    ticker = str(entry["ticker"]).upper()
    currency = str(entry.get("currency") or "PLN").upper()
    limitations = [
        "no_risk_profile",
        "watchlist_review_only",
        "synthesis_as_of:" + str(synthesis.get("created_at", ""))[:10],
    ]
    if currency != "PLN":
        limitations.append("fx_caveat")
    key_points = [str(p).strip() for p in synthesis.get("key_points", []) if str(p).strip()]
    risks = [str(p).strip() for p in synthesis.get("risks", []) if str(p).strip()]
    held_text_en = (
        f"Already held: {held_share} of covered portfolio value."
        if held_share
        else "Not currently held in covered positions."
    )
    held_text_pl = (
        f"Już posiadane: {held_share} wartości pokrytego portfela."
        if held_share
        else "Obecnie brak w pokrytych pozycjach."
    )
    created_dt = _parse_dt(synthesis.get("created_at"))
    created_date = (
        created_dt.astimezone(WARSAW).date() if created_dt is not None else run_date
    )
    return _make_item(
        rule_id=RULE_WATCHLIST,
        subject_key=f"watchlist:{ticker}",
        kind="watchlist_candidate",
        severity="info",
        priority=5,
        subject={
            "ticker": ticker,
            "portfolio_id": None,
            "tier_bucket": None,
            "instrument_kind": entry.get("asset_class"),
            "currency": currency,
        },
        title_en=f"Watchlist review candidate: {ticker}",
        title_pl=f"Temat do przeglądu z watchlisty: {ticker}",
        rationale_en=(
            f"On your watchlist, for review: {ticker}. Synthesis as of "
            f"{created_date.isoformat()}: {'; '.join(key_points[:3])}. {held_text_en}"
        ),
        rationale_pl=(
            f"Na Twojej watchliście do przeglądu: {ticker}. Synteza na "
            f"{created_date.isoformat()}: {'; '.join(key_points[:3])}. {held_text_pl}"
        ),
        downside_en=(
            f"Downside from synthesis: {'; '.join(risks[:3])}. Market and FX risk: "
            "you may lose capital. Screening note only. Not investment or tax advice."
        ),
        downside_pl=(
            f"Ryzyka z syntezy: {'; '.join(risks[:3])}. Ryzyko rynkowe i walutowe: "
            "możesz stracić kapitał. To tylko notatka przeglądowa. To nie porada "
            "inwestycyjna ani podatkowa."
        ),
        limitations=limitations,
        evidence={
            "basis": "synthesis",
            "synthesis_date": created_date.isoformat(),
            "key_points_count": len(key_points),
            "risks_count": len(risks),
            "held_share": held_share,
            "as_of": as_of,
        },
        freshness={
            "snapshot_date": as_of,
            "price_date": entry.get("price_date"),
            "fx_date": entry.get("fx_date"),
        },
        as_of=as_of,
    )


def _watchlist_reason(
    entry: dict[str, Any],
    synthesis: dict[str, Any] | None,
    *,
    now: datetime,
    concentration_subjects: set[str],
) -> str | None:
    if entry.get("reason_code"):
        return str(entry["reason_code"])
    ticker = str(entry.get("ticker") or "").upper()
    if not ticker:
        return "symbol_missing"
    if ticker in concentration_subjects:
        return "concentration_warning"
    today = now.astimezone(WARSAW).date()
    price_date = _parse_date(entry.get("price_date"))
    if price_date is None:
        return "price_stale"
    if entry.get("price_source") == "gpw_prior_close" or price_date < today:
        return "price_stale"
    currency = str(entry.get("currency") or "PLN").upper()
    if currency != "PLN":
        fx_date = _parse_date(entry.get("fx_date"))
        if fx_date is None or entry.get("fx_rate") is None:
            return "fx_missing"
        if (today - fx_date).days > FX_FRESHNESS_DAYS:
            return "fx_stale"
    if synthesis is None:
        return "synthesis_missing"
    created = _parse_dt(synthesis.get("created_at"))
    if created is None:
        return "synthesis_missing"
    if (today - created.astimezone(WARSAW).date()).days > SYNTHESIS_MAX_AGE_DAYS:
        return "synthesis_stale"
    key_points = [str(p).strip() for p in synthesis.get("key_points", []) if str(p).strip()]
    risks = [str(p).strip() for p in synthesis.get("risks", []) if str(p).strip()]
    if not key_points or not risks:
        return "synthesis_incomplete"
    return None


def validate_item(item: dict[str, Any]) -> bool:
    """Reject malformed/screening items (empty title/rationale/downside)."""
    for lang in ("en", "pl"):
        for key in ("title", "rationale", "downside"):
            text = (item.get(key) or {}).get(lang)
            if not isinstance(text, str) or not text.strip():
                return False
    return bool(item.get("disclaimer_key"))


def generate_suggestions(
    report: dict[str, Any],
    watchlist: Sequence[dict[str, Any]],
    syntheses: dict[str, dict[str, Any]],
    now: datetime,
    *,
    placement_queries: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pure deterministic suggestion evaluation (no I/O, no LLM, no clock)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    run_date = now.astimezone(WARSAW).date()
    as_of = run_date.isoformat()
    positions: list[dict[str, Any]] = list(report.get("positions") or [])

    wallets: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for position in positions:
        wallets[int(position.get("portfolio_id") or 0)].append(position)

    wallet_reasons: dict[int, str] = {}
    for portfolio_id, wallet_positions in wallets.items():
        reasons = {_position_reason(p, None) for p in wallet_positions}
        if "negative_units" in reasons:
            wallet_reasons[portfolio_id] = "negative_units"
        elif "snapshot_stale" in reasons:
            wallet_reasons[portfolio_id] = "snapshot_stale"

    items: list[dict[str, Any]] = []
    position_rows: list[tuple[str, dict[str, Any], str | None]] = []
    watchlist_rows: list[tuple[str, dict[str, Any], str | None]] = []
    suppressed_warnings: list[dict[str, str]] = []

    # 0 — data blockers and position gating.
    eligible: list[dict[str, Any]] = []
    wallet_blocker_emitted: set[int] = set()
    for index, position in enumerate(positions):
        portfolio_id = int(position.get("portfolio_id") or 0)
        wallet_reason = wallet_reasons.get(portfolio_id)
        issues = _issue_codes(position)
        if wallet_reason == "negative_units" and portfolio_id not in wallet_blocker_emitted:
            items.append(
                _wallet_blocker_item(position, reason=wallet_reason, as_of=as_of)
            )
            wallet_blocker_emitted.add(portfolio_id)
        elif wallet_reason is None and set(issues) & _DATA_BLOCK_ISSUES:
            blocker_codes = [c for c in issues if c in _DATA_BLOCK_ISSUES]
            if blocker_codes:
                items.append(
                    _position_blocker_item(position, codes=blocker_codes, as_of=as_of)
                )
        reason = _position_reason(position, wallet_reason)
        if reason is None and position.get("tier_bucket") not in {"long", "savings"}:
            reason = "unassigned_tier"
        if reason is None and not position.get("value_complete"):
            reason = issues[0] if issues else "value_incomplete"
        eval_key = (
            f"holding:{position.get('portfolio_id')}:{position.get('ticker')}:{index}"
        )
        position_rows.append((eval_key, position, reason))
        if reason is None:
            eligible.append(position)

    # 1 — tier precondition (unassigned positions outside stale/blocked wallets).
    unassigned = [
        p
        for p in positions
        if p.get("tier_bucket") not in {"long", "savings"}
        and wallet_reasons.get(int(p.get("portfolio_id") or 0))
        not in {"snapshot_stale", "negative_units"}
    ]
    if unassigned:
        item = _placement_precondition_item(len(unassigned), as_of=as_of)
        items.append(item)

    # 2 — coverage guard and warnings.
    total_positions = len(positions)
    eligible_count = len(eligible)
    coverage_ratio = (
        Decimal(eligible_count) / Decimal(total_positions)
        if total_positions > 0
        else Decimal(1)
    )

    total_value = sum(
        (Decimal(p["value_pln"]) for p in eligible if p.get("value_pln") is not None),
        Decimal(0),
    )
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for position in eligible:
        if position.get("value_pln") is not None:
            by_ticker[str(position["ticker"]).upper()].append(position)
    # Concentration subjects are computed from eligible covered value even when
    # the coverage guard suppresses the warning (watchlist exclusion still applies).
    concentration_subjects: set[str] = set()
    if total_value > 0:
        for ticker in sorted(by_ticker):
            group = by_ticker[ticker]
            value = sum((Decimal(p["value_pln"]) for p in group), Decimal(0))
            if value / total_value >= CONCENTRATION_THRESHOLD:
                concentration_subjects.add(ticker)
    if total_value > 0 and coverage_ratio >= MIN_WARNING_COVERAGE:
        for ticker in sorted(concentration_subjects):
            group = by_ticker[ticker]
            items.append(_concentration_item(ticker, group, total_value, as_of))
        by_currency: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for position in eligible:
            currency = str(position.get("currency") or "PLN").upper()
            if currency != "PLN" and position.get("value_pln") is not None:
                by_currency[currency].append(position)
        for currency in sorted(by_currency):
            group = by_currency[currency]
            value = sum((Decimal(p["value_pln"]) for p in group), Decimal(0))
            if value / total_value >= CURRENCY_THRESHOLD:
                items.append(_currency_item(currency, group, total_value, as_of))
    else:
        if total_positions > 0 and eligible_count > 0:
            suppressed_warnings.append(
                {
                    "rule_id": RULE_CONCENTRATION,
                    "reason_code": "insufficient_coverage",
                    "detail": _ratio_s(coverage_ratio) or "0",
                }
            )
            suppressed_warnings.append(
                {
                    "rule_id": RULE_CURRENCY,
                    "reason_code": "insufficient_coverage",
                    "detail": _ratio_s(coverage_ratio) or "0",
                }
            )

    # Tier mismatch + bond savings note (assigned tiers only, eligible only).
    for position in eligible:
        tier = position.get("tier_bucket")
        kind = position.get("instrument_kind")
        if tier == "savings" and kind in {"stock", "etf"}:
            items.append(_tier_mismatch_item(position, as_of))
        if tier == "savings" and kind == "bond":
            items.append(_bond_savings_item(position, as_of))

    # 3 — coverage warning for non-stale excluded positions.
    coverage_excluded = [
        p
        for p in positions
        if not (p.get("value_complete") and p.get("pnl_complete"))
        and wallet_reasons.get(int(p.get("portfolio_id") or 0)) != "snapshot_stale"
    ]
    if coverage_excluded:
        items.append(_coverage_item(coverage_excluded, total_positions, as_of))

    # 4 — optional placement queries (on-demand placement notes).
    for query in placement_queries or []:
        items.append(
            evaluate_placement(
                tier=query.get("tier"),
                instrument_kind=str(query.get("instrument_kind") or "other"),
                horizon_months=query.get("horizon_months"),
                wrapper=query.get("wrapper"),
                currency=str(query.get("currency") or "PLN"),
                ticker=query.get("ticker"),
                now=now,
            )
        )

    # 5 — watchlist candidates (gated, capped at 3 by caps below).
    watchlist_generated: list[dict[str, Any]] = []
    for raw_entry in watchlist:
        entry = dict(raw_entry)
        ticker = str(entry.get("ticker") or "").upper()
        entry["ticker"] = ticker
        synthesis = syntheses.get(ticker)
        reason = _watchlist_reason(
            entry, synthesis, now=now, concentration_subjects=concentration_subjects
        )
        subject = {
            "ticker": ticker or None,
            "portfolio_id": None,
            "tier_bucket": None,
            "instrument_kind": entry.get("asset_class"),
            "currency": entry.get("currency"),
        }
        subject_key = f"watchlist:{ticker or 'unknown'}"
        watchlist_rows.append((subject_key, entry, reason))
        if reason is not None:
            continue
        held_value = sum(
            (
                Decimal(p["value_pln"])
                for p in positions
                if str(p.get("ticker") or "").upper() == ticker
                and p.get("value_pln") is not None
                and p.get("tier_bucket") in {"long", "savings"}
                and _position_reason(
                    p, wallet_reasons.get(int(p.get("portfolio_id") or 0))
                )
                is None
            ),
            Decimal(0),
        )
        held_share = (
            _pct_text(_ratio_s(held_value / total_value))
            if total_value > 0 and held_value > 0
            else None
        )
        item = _watchlist_candidate_item(
            entry,
            synthesis or {},
            held_share=held_share,
            as_of=as_of,
            run_date=run_date,
        )
        watchlist_generated.append(item)

    watchlist_generated.sort(
        key=lambda it: (
            -int(it["priority"]),
            str(it["evidence"].get("synthesis_date") or ""),
            str(it["subject"].get("ticker") or ""),
        )
    )
    items.extend(watchlist_generated)
    items = [item for item in items if validate_item(item)]

    # Dedup by (rule_id, subject_key), keeping first deterministic.
    items.sort(
        key=lambda it: (
            int(it["priority"]),
            str(it["subject"].get("ticker") or ""),
            int(it["subject"].get("portfolio_id") or 0),
            str(it["rule_id"]),
            str(it["subject_key"]),
        )
    )
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for item in items:
        key = (str(item["rule_id"]), str(item["subject_key"]))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(item)

    # Apply caps; record overflow.
    capped: list[dict[str, Any]] = []
    watchlist_count = 0
    suppressed_keys: list[dict[str, str]] = []
    for item in deduped:
        if item["rule_id"] == RULE_WATCHLIST:
            if watchlist_count >= MAX_WATCHLIST_ITEMS:
                suppressed_keys.append(
                    {"rule_id": item["rule_id"], "subject_key": item["subject_key"]}
                )
                continue
            watchlist_count += 1
        if len(capped) >= MAX_TOTAL_ITEMS:
            suppressed_keys.append(
                {"rule_id": item["rule_id"], "subject_key": item["subject_key"]}
            )
            continue
        capped.append(item)

    # Evaluation reconciliation for holdings + watchlist items. Only actually
    # surfaced items count as candidates; cap-suppressed ones are explicit
    # suppressed_cap outcomes so counts/not_suggested stay truthful.
    surfaced_positions: set[tuple[int, str]] = set()
    suppressed_positions: set[tuple[int, str]] = set()
    surfaced_watchlist: set[str] = set()
    suppressed_watchlist: set[str] = set()

    def _mark_positions(
        rule_id: str,
        subject_key: str,
        subject: dict[str, Any] | None,
        target: set[tuple[int, str]],
    ) -> None:
        if rule_id == RULE_CONCENTRATION:
            ticker = (
                subject.get("ticker")
                if subject
                else subject_key.split(":", 1)[1]
            )
            for p in positions:
                if str(p.get("ticker") or "").upper() == str(ticker or "").upper():
                    target.add((int(p.get("portfolio_id") or 0), str(p.get("ticker") or "")))
        elif rule_id == RULE_CURRENCY:
            currency = (
                subject.get("currency")
                if subject
                else subject_key.split(":", 1)[1]
            )
            for p in positions:
                if str(p.get("currency") or "").upper() == str(currency or "").upper():
                    target.add((int(p.get("portfolio_id") or 0), str(p.get("ticker") or "")))
        elif rule_id in {RULE_TIER_MISMATCH, RULE_BOND_SAVINGS}:
            if subject:
                pid = int(subject.get("portfolio_id") or 0)
                ticker = str(subject.get("ticker") or "")
            else:
                parts = subject_key.split(":")
                pid = int(parts[0]) if parts and parts[0].isdigit() else 0
                ticker = parts[1] if len(parts) > 1 else ""
            for p in positions:
                if (
                    int(p.get("portfolio_id") or 0) == pid
                    and str(p.get("ticker") or "") == ticker
                ):
                    target.add((pid, ticker))

    for item in capped:
        rule_id = str(item["rule_id"])
        subject_key = str(item.get("subject_key") or "")
        if rule_id == RULE_WATCHLIST:
            ticker = str((item.get("subject") or {}).get("ticker") or "").upper()
            surfaced_watchlist.add(f"watchlist:{ticker}")
        else:
            _mark_positions(
                rule_id, subject_key, item.get("subject"), surfaced_positions
            )
    for entry in suppressed_keys:
        rule_id = str(entry.get("rule_id") or "")
        subject_key = str(entry.get("subject_key") or "")
        if rule_id == RULE_WATCHLIST:
            suppressed_watchlist.add(subject_key)
        else:
            _mark_positions(rule_id, subject_key, None, suppressed_positions)

    eval_rows: list[tuple[str, str, str]] = []
    not_suggested: list[dict[str, Any]] = []
    for eval_key, position, reason in position_rows:
        key = (int(position.get("portfolio_id") or 0), str(position.get("ticker") or ""))
        if key in surfaced_positions:
            outcome = "candidate"
            reason_code = None
        else:
            outcome = "none"
            if key in suppressed_positions:
                reason_code = "suppressed_cap"
                detail = "candidate suppressed by caps (see suppressed count)"
            else:
                reason_code = reason or "no_trigger"
                detail = (
                    "position excluded from screening" if reason else "no screening trigger"
                )
            not_suggested.append(
                {
                    "subject_key": eval_key,
                    "subject": _subject_from_position(position),
                    "reason_code": reason_code,
                    "detail": detail,
                }
            )
        eval_rows.append((eval_key, outcome, reason_code or ""))
    for subject_key, entry, reason in watchlist_rows:
        if subject_key in surfaced_watchlist:
            outcome = "candidate"
            reason_code = None
        else:
            outcome = "none"
            if subject_key in suppressed_watchlist:
                reason_code = "suppressed_cap"
                detail = "candidate suppressed by caps (see suppressed count)"
            else:
                reason_code = reason or "no_trigger"
                detail = (
                    "watchlist item excluded from screening"
                    if reason
                    else "no screening trigger"
                )
            not_suggested.append(
                {
                    "subject_key": subject_key,
                    "subject": {
                        "ticker": entry.get("ticker") or None,
                        "portfolio_id": None,
                        "tier_bucket": None,
                        "instrument_kind": entry.get("asset_class"),
                        "currency": entry.get("currency"),
                    },
                    "reason_code": reason_code,
                    "detail": detail,
                }
            )
        eval_rows.append((subject_key, outcome, reason_code or ""))
    candidates_count = sum(1 for _k, outcome, _r in eval_rows if outcome == "candidate")
    none_count = sum(1 for _k, outcome, _r in eval_rows if outcome == "none")
    for row in not_suggested:
        if row.get("reason_code") == "unassigned_tier":
            row["detail"] = "assign a wallet tier to receive placement guidance"
        if row.get("reason_code") == "cost_conflict":
            row["detail"] = "conflicting cost basis; verify position with your broker"
        if row.get("reason_code") == "snapshot_stale":
            row["detail"] = "snapshot older than expected; wallet withheld from screening"
        if row.get("reason_code") == "price_stale":
            row["detail"] = "stale price; ticker excluded from screening"
        subject = row.get("subject") or {}
        if subject.get("instrument_kind") == "bond" and "valuation_change" not in row.get(
            "detail", ""
        ):
            row["detail"] = (
                str(row.get("detail", ""))
                + "; bond valuation change is accrual/carry, not capital appreciation"
            ).strip("; ")
    dedup_not = not_suggested

    return {
        "schema_version": SCHEMA_VERSION,
        "engine_version": ENGINE_VERSION,
        "as_of": as_of,
        "suggestions": capped,
        "not_suggested": dedup_not,
        "meta": {
            "counts": {
                "evaluated": candidates_count + none_count,
                "candidates": candidates_count,
                "none": none_count,
            },
            "suppressed": len(suppressed_keys),
            "suppressed_keys": suppressed_keys,
            "suppressed_warnings": suppressed_warnings,
            "caps": {"total": MAX_TOTAL_ITEMS, "watchlist": MAX_WATCHLIST_ITEMS},
        },
    }


def load_watchlist_data(
    conn: sqlite3.Connection, *, now: datetime
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load watchlist price/FX freshness + fresh syntheses from SQLite."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    today = now.astimezone(WARSAW).date()
    try:
        tickers = resolve_watchlist(conn, None)
    except SynthesisConfigError:
        tickers = []
    items: list[dict[str, Any]] = []
    syntheses: dict[str, dict[str, Any]] = {}
    for raw_ticker in tickers:
        ticker = str(raw_ticker).strip().upper()
        if not ticker:
            continue
        entry: dict[str, Any] = {
            "ticker": ticker,
            "reason_code": None,
            "asset_class": None,
            "currency": "PLN",
        }
        symbol = conn.execute(
            "SELECT ticker, exchange, asset_class, currency FROM symbols "
            "WHERE active = 1 AND UPPER(ticker) = ? "
            "ORDER BY CASE WHEN exchange = 'GPW' THEN 0 ELSE 1 END, id LIMIT 1",
            (ticker,),
        ).fetchone()
        if symbol is None:
            entry["reason_code"] = "symbol_missing"
            items.append(entry)
        else:
            entry["asset_class"] = symbol["asset_class"]
            currency = str(symbol["currency"] or "").strip().upper() or "PLN"
            price = conn.execute(
                "SELECT date, close, currency FROM prices "
                "WHERE ticker = ? AND exchange = ? AND source = 'gpw_xls' "
                "AND date <= ? ORDER BY date DESC LIMIT 1",
                (symbol["ticker"], symbol["exchange"], today.isoformat()),
            ).fetchone()
            if price is None:
                entry["reason_code"] = "price_missing"
            else:
                price_date = _parse_date(price["date"])
                entry["price_date"] = price_date.isoformat() if price_date else None
                entry["price_source"] = (
                    "gpw_close"
                    if price_date == today
                    else "gpw_prior_close"
                )
                entry["price"] = price["close"]
                if not str(symbol["currency"] or "").strip() and price["currency"]:
                    currency = str(price["currency"]).strip().upper()
            entry["currency"] = currency
            if currency != "PLN":
                fx = conn.execute(
                    "SELECT date, rate FROM fx_rates "
                    "WHERE base = ? AND quote = 'PLN' AND source = 'nbp' "
                    "AND date <= ? ORDER BY date DESC LIMIT 1",
                    (currency, today.isoformat()),
                ).fetchone()
                if fx is None:
                    entry["reason_code"] = entry["reason_code"] or "fx_missing"
                else:
                    entry["fx_rate"] = fx["rate"]
                    entry["fx_date"] = fx["date"]
                    fx_date = _parse_date(fx["date"])
                    if fx_date is None or (today - fx_date).days > FX_FRESHNESS_DAYS:
                        entry["reason_code"] = entry["reason_code"] or "fx_stale"
            items.append(entry)
        syn = conn.execute(
            "SELECT created_at, output_json FROM synthesis_outputs "
            "WHERE kind = 'company' AND subject = ? AND prompt_version = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (ticker, SYNTHESIS_PROMPT_VERSION),
        ).fetchone()
        if syn is not None:
            try:
                output = json.loads(syn["output_json"])
            except ValueError:
                output = {}
            if not isinstance(output, dict):
                output = {}
            syntheses[ticker] = {
                "created_at": syn["created_at"],
                "key_points": output.get("key_points") or [],
                "risks": output.get("risks") or [],
                "text": output.get("text") or "",
            }
    return items, syntheses


_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATE_ONLY_KEYS = {
    "as_of",
    "snapshot_date",
    "price_date",
    "fx_date",
    "synthesis_as_of",
    "resolved_at",
}


def _normalize_material(value: Any) -> Any:
    if isinstance(value, str):
        return _DATE_RE.sub("<date>", value)
    if isinstance(value, dict):
        return {
            k: _normalize_material(v)
            for k, v in value.items()
            if k not in _DATE_ONLY_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_material(v) for v in value]
    return value


def _material_payload(item: dict[str, Any]) -> dict[str, Any]:
    """Stable state signature: date-only fields do not count as change."""
    return _normalize_material(
        {
            "rule_id": item.get("rule_id"),
            "kind": item.get("kind"),
            "severity": item.get("severity"),
            "priority": item.get("priority"),
            "subject": item.get("subject"),
            "title": item.get("title"),
            "rationale": item.get("rationale"),
            "downside": item.get("downside"),
            "limitations": item.get("limitations"),
            "evidence": item.get("evidence"),
            "disclaimer_key": item.get("disclaimer_key"),
        }
    )


def persist_suggestions(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    subscriber_id: int = 0,
    now: datetime | None = None,
    cooldown_days: int = COOLDOWN_DAYS,
) -> dict[str, Any]:
    """Persist items with anti-spam state.

    Returns ``emitted`` (new/changed/cooldown transitions), ``resolved`` (new
    resolved transitions), ``today_active`` (all current active payload items
    for the daily briefing) and ``resolved_today`` (resolved notices emitted
    today, kept for same-day reruns).
    """
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now_iso = now.isoformat(timespec="seconds")
    today = now.astimezone(WARSAW).date()
    emitted: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    suppressed_keys = {
        (str(e.get("rule_id")), str(e.get("subject_key")))
        for e in (payload.get("meta", {}).get("suppressed_keys") or [])
    }
    current_keys: set[tuple[str, str]] = set()
    current_items = list(payload.get("suggestions") or [])
    for item in current_items:
        rule_id = str(item["rule_id"])
        subject_key = str(item.get("subject_key") or "")
        current_keys.add((rule_id, subject_key))
        existing = conn.execute(
            "SELECT * FROM suggestions WHERE subscriber_id = ? AND rule_id = ? "
            "AND subject_key = ? AND status = 'active' "
            "ORDER BY last_emitted_at DESC LIMIT 1",
            (subscriber_id, rule_id, subject_key),
        ).fetchone()
        serialized = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if existing is None:
            conn.execute(
                "DELETE FROM suggestions WHERE subscriber_id = ? AND rule_id = ? "
                "AND subject_key = ? AND status = 'resolved'",
                (subscriber_id, rule_id, subject_key),
            )
            conn.execute(
                "INSERT INTO suggestions "
                "(id, subscriber_id, rule_id, subject_key, kind, payload_json, "
                " first_seen_at, last_emitted_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')",
                (
                    item["id"],
                    subscriber_id,
                    rule_id,
                    subject_key,
                    item["kind"],
                    serialized,
                    now_iso,
                    now_iso,
                ),
            )
            emitted.append(item)
            continue
        old_payload = json.loads(existing["payload_json"])
        old_material = json.dumps(
            _material_payload(old_payload), ensure_ascii=False, sort_keys=True
        )
        new_material = json.dumps(
            _material_payload(item), ensure_ascii=False, sort_keys=True
        )
        old_last = _parse_dt(existing["last_emitted_at"]) or now
        cooldown_elapsed = (now - old_last) >= timedelta(days=cooldown_days)
        if old_material != new_material or cooldown_elapsed:
            conn.execute(
                "UPDATE suggestions SET id = ?, payload_json = ?, kind = ?, "
                "last_emitted_at = ? WHERE subscriber_id = ? AND id = ?",
                (
                    item["id"],
                    serialized,
                    item["kind"],
                    now_iso,
                    subscriber_id,
                    existing["id"],
                ),
            )
            emitted.append(item)
    active_rows = conn.execute(
        "SELECT * FROM suggestions WHERE subscriber_id = ? AND status = 'active'",
        (subscriber_id,),
    ).fetchall()
    for row in active_rows:
        key = (str(row["rule_id"]), str(row["subject_key"]))
        if key in current_keys or key in suppressed_keys:
            continue
        conn.execute(
            "UPDATE suggestions SET status = 'resolved', last_emitted_at = ? "
            "WHERE subscriber_id = ? AND id = ?",
            (now_iso, subscriber_id, row["id"]),
        )
        resolved.append(
            {
                "id": row["id"],
                "rule_id": row["rule_id"],
                "subject_key": row["subject_key"],
                "kind": "resolved",
                "status": "resolved",
                "resolved_at": now_iso,
                "title": json.loads(row["payload_json"]).get("title"),
            }
        )
    conn.commit()
    resolved_today: list[dict[str, Any]] = []
    for row in conn.execute(
        "SELECT * FROM suggestions WHERE subscriber_id = ? AND status = 'resolved'",
        (subscriber_id,),
    ).fetchall():
        last = _parse_dt(row["last_emitted_at"])
        if last is None or last.astimezone(WARSAW).date() != today:
            continue
        resolved_today.append(
            {
                "id": row["id"],
                "rule_id": row["rule_id"],
                "subject_key": row["subject_key"],
                "kind": "resolved",
                "status": "resolved",
                "resolved_at": row["last_emitted_at"],
                "title": json.loads(row["payload_json"]).get("title"),
            }
        )
    return {
        "emitted": emitted,
        "resolved": resolved,
        "today_active": current_items,
        "resolved_today": resolved_today,
    }


def evaluate_and_persist_suggestions(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    subscriber_id: int = 0,
    placement_queries: Sequence[dict[str, Any]] | None = None,
    report: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load DB inputs, run the pure engine, persist anti-spam state."""
    now = now or datetime.now(UTC)
    if report is None:
        report = compute_pl_report(conn, now=now)
    watchlist, syntheses = load_watchlist_data(conn, now=now)
    payload = generate_suggestions(
        report,
        watchlist,
        syntheses,
        now,
        placement_queries=placement_queries,
    )
    persisted = persist_suggestions(conn, payload, subscriber_id=subscriber_id, now=now)
    return payload, persisted


def format_suggestions_section(
    items: Sequence[dict[str, Any]],
    *,
    language: str = "pl",
    meta: dict[str, Any] | None = None,
    resolved: Sequence[dict[str, Any]] | None = None,
    title: str | None = None,
) -> str:
    """Format suggestion items as Discord text with mandatory disclaimers."""
    lang = language if language in {"pl", "en"} else "pl"
    lines: list[str] = []
    if title:
        lines.append(f"**{title}**")
    for item in items:
        item_title = (item.get("title") or {}).get(lang) or (item.get("title") or {}).get("en") or ""
        rationale = (item.get("rationale") or {}).get(lang) or (item.get("rationale") or {}).get("en") or ""
        downside = (item.get("downside") or {}).get(lang) or (item.get("downside") or {}).get("en") or ""
        lines.append(f"- **{item_title}**")
        if rationale:
            lines.append(f"  {rationale}")
        if downside:
            lines.append(f"  {downside}")
    for resolved_item in resolved or []:
        resolved_title_map = resolved_item.get("title") or {}
        resolved_title = (
            resolved_title_map.get(lang)
            or resolved_title_map.get("en")
            or resolved_item.get("rule_id", "")
        )
        lines.append(
            f"- Resolved: {resolved_title}"
            if lang == "en"
            else f"- Rozwiązano: {resolved_title}"
        )
    if meta:
        counts = meta.get("counts") or {}
        suppressed = meta.get("suppressed", 0)
        shown = len(items) + len(resolved or [])
        if lang == "en":
            lines.append(
                f"Shown in this section: {shown}; evaluated overall: "
                f"{counts.get('evaluated', 0)}; not surfaced overall: "
                f"{counts.get('none', 0)}; suppressed by caps overall: {suppressed}."
            )
        else:
            lines.append(
                f"Pokazano w tej sekcji: {shown}; oceniono łącznie: "
                f"{counts.get('evaluated', 0)}; bez wyniku łącznie: "
                f"{counts.get('none', 0)}; wstrzymane limitem łącznie: {suppressed}."
            )
        if meta.get("suppressed_warnings"):
            coverage_pct = MIN_WARNING_COVERAGE * 100
            lines.append(
                f"Concentration/currency warnings withheld: coverage below "
                f"{coverage_pct:.0f}%."
                if lang == "en"
                else f"Ostrzeżenia o koncentracji i walutach wstrzymane: pokrycie "
                f"poniżej {coverage_pct:.0f}%."
            )
    lines.append("")
    lines.append(DISCLAIMER[lang])
    return "\n".join(lines).strip()
