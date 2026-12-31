"""User-facing formatting for the investor-approved P/L report (Phase 3.5).

Keeps wording guardrails from the investor review: informational unrealized
P/L only, securities-only scope, explicit no-ledger realized P/L, current-FX
translation warning, bond valuation-change label, and no action language.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TIER_LABELS: dict[str, dict[str, str]] = {
    "pl": {
        "long": "Długoterminowy (IKE/IKZE/OKI)",
        "savings": "Oszczędności (3–12 mies.)",
        "unassigned": "Nieprzypisany",
    },
    "en": {
        "long": "Long-term (IKE/IKZE/OKI)",
        "savings": "Savings (3–12 months)",
        "unassigned": "Unassigned",
    },
}

TEXT: dict[str, dict[str, str]] = {
    "pl": {
        "title": "Wyniki portfela (P/L niezrealizowany) — stan na {date}",
        "tier_line": (
            "**{tier}** — {v}/{n} wycenionych, {p}/{n} z P/L: "
            "wartość {value} PLN, koszt {cost} PLN, P/L {pl} PLN ({pct})"
        ),
        "tier_partial": " (częściowy sumowany zakres — brakujące pozycje wymieniono niżej)",
        "no_covered": "brak wycenionych pozycji",
        "position": "- {ticker} ({wallet}): wartość {value} PLN; P/L {pl_native} {currency} ({pct}); wg bieżącego FX {pl_pln} PLN",
        "position_missing": "brak P/L",
        "issue_prefix": "dane niepełne: ",
        "unassigned_note": "Pozycje bez przypisanego przedziału są wyłączone z sum długo- i krótkoterminowych.",
        "realized": "P/L zrealizowany: brak danych — brak historii transakcji (ledger).",
        "scope": "Tylko papiery wartościowe; bez gotówki, zobowiązań, dywidend, odsetek, opłat, podatków i wpływu FX na koszt nabycia.",
        "fx": "P/L wg bieżącego FX to przeliczenie wyniku w walucie waloru po bieżącym kursie NBP; nie obejmuje zysku/straty z FX na zainwestowanym kapitale.",
        "bonds": "Wycena obligacji pochodzi z migawki myfund i oznacza zmianę wyceny, a nie zysk kapitałowy.",
        "cost": "Koszt nabycia: migawka myfund; uwzględnianie opłat niepotwierdzone.",
        "tier": "Przedział portfela przypisany przez właściciela.",
        "advice": "Przed podatkiem; to nie jest porada inwestycyjna ani podatkowa. Traktowanie podatkowe kont nie jest oceniane.",
        "suggestions": "Rekomendacje kupna/sprzedaży nie są jeszcze dostępne w tej wersji.",
    },
    "en": {
        "title": "Portfolio P/L (unrealized) — as of {date}",
        "tier_line": (
            "**{tier}** — {v}/{n} valued, {p}/{n} with P/L: "
            "value {value} PLN, cost {cost} PLN, P/L {pl} PLN ({pct})"
        ),
        "tier_partial": " (covered subtotal — missing positions listed below)",
        "no_covered": "no valued positions",
        "position": "- {ticker} ({wallet}): value {value} PLN; P/L {pl_native} {currency} ({pct}); at current FX {pl_pln} PLN",
        "position_missing": "P/L unavailable",
        "issue_prefix": "incomplete data: ",
        "unassigned_note": "Positions without an assigned tier are excluded from long-term and savings totals.",
        "realized": "Realized P/L: not available — no transaction ledger.",
        "scope": "Securities only; excludes cash, liabilities, dividends, interest, fees, taxes, and FX effects on invested cost.",
        "fx": "Current-FX P/L translates local-currency P/L at the current NBP rate; excludes FX gain/loss on invested capital.",
        "bonds": "Bond provider valuations are shown as valuation changes, not capital gains.",
        "cost": "Cost basis: myfund snapshot; fee treatment not verified.",
        "tier": "Tier owner-assigned.",
        "advice": "Pre-tax; not investment or tax advice. Wrapper tax treatment not assessed.",
        "suggestions": "Buy/sell suggestions are not available in this version yet.",
    },
}

ISSUE_LABELS: dict[str, dict[str, str]] = {
    "pl": {
        "zero_units": "zerowa liczba jednostek",
        "negative_units": "ujemna liczba jednostek",
        "missing_units": "brak liczby jednostek",
        "avg_cost_non_positive": "niepoprawny koszt średni",
        "cost_non_positive": "niepoprawny koszt nabycia",
        "cost_missing": "brak kosztu nabycia",
        "cost_conflict": "sprzeczny koszt nabycia",
        "currency_conflict": "sprzeczna waluta",
        "currency_missing": "brak waluty",
        "cost_currency_unknown": "nieustalona waluta kosztu",
        "myfund_valuation_ambiguous": "niejednoznaczna wycena myfund",
        "myfund_valuation_conflict": "sprzeczna wycena myfund",
        "invalid_price": "niepoprawna cena",
        "source_conflict": "różnica ceny GPW i myfund",
        "prior_close": "ostatnie zamknięcie GPW",
        "stale_price": "nieaktualna cena",
        "price_missing": "brak ceny",
        "fx_missing": "brak kursu FX",
        "fx_stale": "nieaktualny kurs FX",
        "fx_date_missing": "brak daty FX",
        "unsupported_base_currency": "nieobsługiwana waluta bazowa",
    },
    "en": {
        "zero_units": "zero units",
        "negative_units": "negative units",
        "missing_units": "missing units",
        "avg_cost_non_positive": "invalid average cost",
        "cost_non_positive": "invalid cost basis",
        "cost_missing": "missing cost basis",
        "cost_conflict": "conflicting cost basis",
        "currency_conflict": "conflicting currency",
        "currency_missing": "missing currency",
        "cost_currency_unknown": "unknown cost currency",
        "myfund_valuation_ambiguous": "ambiguous myfund valuation",
        "myfund_valuation_conflict": "conflicting myfund valuation",
        "invalid_price": "invalid price",
        "source_conflict": "GPW/myfund price difference",
        "prior_close": "prior GPW close",
        "stale_price": "stale price",
        "price_missing": "missing price",
        "fx_missing": "missing FX rate",
        "fx_stale": "stale FX rate",
        "fx_date_missing": "missing FX date",
        "unsupported_base_currency": "unsupported base currency",
    },
}


def _pct(value: str | None) -> str:
    if value is None:
        return "—"
    number = Decimal(value) * Decimal(100)
    quantized = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized}%"


def _money(value: str | None) -> str:
    return "—" if value is None else value


def _issues(codes: list[str], labels: dict[str, str]) -> str:
    if not codes:
        return ""
    translated = [labels.get(code, code) for code in codes]
    return ", ".join(translated)


def format_pl_report(
    report: dict[str, Any], *, language: str = "pl", detail: bool = True
) -> str:
    """Format a P/L report as Discord-ready text (PL/EN)."""
    lang = language if language in TEXT else "pl"
    labels = TEXT[lang]
    tier_labels = TIER_LABELS[lang]
    issue_labels = ISSUE_LABELS[lang]
    positions: list[dict[str, Any]] = list(report.get("positions", []))
    positions_by_tier: dict[str, list[dict[str, Any]]] = {}
    for position in positions:
        positions_by_tier.setdefault(str(position["tier_bucket"]), []).append(position)

    lines = [f"**{labels['title'].format(date=report['as_of'])}**"]
    for tier in ("long", "savings", "unassigned"):
        block = report["tiers"][tier]
        if block["positions_total"] == 0:
            continue
        tier_header = tier_labels[tier]
        if block["value_covered_positions"] == 0:
            lines.append(f"**{tier_header}** — {labels['no_covered']} ({block['positions_total']})")
        else:
            line = labels["tier_line"].format(
                tier=tier_header,
                v=block["value_covered_positions"],
                p=block["pnl_covered_positions"],
                n=block["positions_total"],
                value=_money(block["market_value_pln_covered"]),
                cost=_money(block["cost_basis_pln_covered"]),
                pl=_money(block["unrealized_pl_pln_covered"]),
                pct=_pct(block["unrealized_pl_pct_covered"]),
            )
            if block["coverage_warning"]:
                line += labels["tier_partial"]
            lines.append(line)
        if detail:
            for position in positions_by_tier.get(tier, []):
                if position["unrealized_pl_native"] is not None:
                    body = labels["position"].format(
                        ticker=position["ticker"],
                        wallet=position["wallet_name"],
                        value=_money(position["value_pln"]),
                        pl_native=position["unrealized_pl_native"],
                        currency=position["currency"] or "",
                        pct=_pct(position["unrealized_pl_pct"]),
                        pl_pln=_money(position["unrealized_pl_pln_current_fx"]),
                    )
                else:
                    body = (
                        f"- {position['ticker']} ({position['wallet_name']}): "
                        f"{labels['position_missing']}"
                    )
                if position["issues"]:
                    body += f" [{labels['issue_prefix']}{_issues(position['issues'], issue_labels)}]"
                lines.append(body)
        if tier == "unassigned":
            lines.append(f"_{labels['unassigned_note']}_")

    notes = [
        labels["realized"],
        labels["scope"],
        labels["cost"],
        labels["tier"],
        labels["advice"],
    ]
    currencies = {p["currency"] for p in positions if p["currency"] not in (None, "PLN")}
    if currencies:
        notes.insert(2, labels["fx"])
    if any(p["instrument_kind"] == "bond" for p in positions):
        notes.insert(2, labels["bonds"])
    lines.append("")
    lines.extend(f"- {note}" for note in notes)
    return "\n".join(lines).strip()
