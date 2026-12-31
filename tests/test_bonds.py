"""Investor-approved treasury bond screening guards (Phase 3.7, #34).

Covers the three-state screening model (review candidate / no clear case /
insufficient data), first-period-only arithmetic, category-specific downside,
staleness/conflict gating, official/community dual-source merge, parser
fixtures, persistence/idempotency, wording lint, composer #bonds wiring.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx

from app.bonds.note import (
    DISCLAIMER,
    LOCKED_FEE_PLN,
    MIN_MARGIN_PP,
    MIN_SPREAD_PP,
    TYPES,
    _add_months,
    evaluate_bond_note,
    get_latest_bond_note,
    store_bond_note,
)
from app.briefing import composer
from app.collectors import bonds as bond_collector
from app.collectors.bonds import (
    COMMUNITY_CACHE_URL,
    GUS_CPI_URL,
    HTTP_HEADERS,
    NBP_REF_URL,
    OFFICIAL_BASE,
    OFFICIAL_SLUGS,
    build_bond_inputs,
    parse_community_cache,
    parse_gus_cpi,
    parse_nbp_ref,
    parse_official_offer,
    run_bond_note,
)
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger

NOW = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
TODAY = "2026-12-31"
MONTH = "2026-12"


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "bonds.db")
    apply_migrations(conn)
    return conn


# Verified public 2026-12 offer values as synthetic test inputs (not captures).
OFFER_VALUES = {
    "EDO": ("EDO1236", "inflation_linked", "5.35", "2.00", "3.00", 120),
    "COI": ("COI1230", "inflation_linked", "4.75", "1.50", "2.00", 48),
    "ROS": ("ROS1232", "inflation_linked", "5.00", "2.00", "2.00", 72),
    "ROD": ("ROD1238", "inflation_linked", "5.60", "2.50", "3.00", 144),
    "TOS": ("TOS1229", "fixed", "4.40", None, "1.00", 36),
    "OTS": ("OTS0327", "fixed", "2.00", None, "99.99", 3),
    "ROR": ("ROR1227", "ref_linked", "4.00", "0.00", "0.50", 12),
    "DOR": ("DOR1228", "ref_linked", "4.15", "0.15", "0.70", 24),
}


def _maturity(code: str) -> str:
    year = 2000 + int(code[-2:])
    month = int(code[-4:-2])
    return date(year, month, 1).isoformat()


def _type_entry(
    type_code: str,
    *,
    first_rate: str | None = None,
    margin: str | None | object = "auto",
    fee: str | None = None,
    category: str | None = None,
    code: str | None = None,
    sale_start: str = "2026-12-01",
    sale_end: str = "2026-12-31",
    conflicts: list[str] | None = None,
    source: str = "official+community",
) -> dict:
    base_code, base_cat, base_rate, base_margin, base_fee, tenor = OFFER_VALUES[type_code]
    cat = category if category is not None else base_cat
    use_code = code or base_code
    if margin == "auto":
        margin = None if cat == "fixed" else base_margin
    return {
        "code": use_code,
        "category": cat,
        "first_rate": base_rate if first_rate is None else first_rate,
        "margin": margin,
        "early_redemption_fee": base_fee if fee is None else fee,
        "sale_window": {"start": sale_start, "end": sale_end},
        "maturity_date": _maturity(use_code),
        "tenor_months": tenor,
        "source": source,
        "conflicts": list(conflicts or []),
    }


def _inputs(
    *,
    offer_month: str = MONTH,
    types: dict | None = None,
    nbp_ref: dict | None | object = "auto",
    cpi: dict | None | object = "auto",
) -> dict:
    if types is None:
        types = {t: _type_entry(t) for t in TYPES}
    if nbp_ref == "auto":
        nbp_ref = {
            "value": "3.75",
            "effective_date": "2026-03-05",
            "publication_date": "2026-03-05",
        }
    if cpi == "auto":
        cpi = {"yoy": "3.1", "month": "2026-11"}
    return {
        "offer_month": offer_month,
        "nbp_ref": nbp_ref,
        "cpi": cpi,
        "types": types,
        "sources": {
            "community_commit": "78b972cd5cc57856377e69e9d6de7f62be481760",
            "official_base": OFFICIAL_BASE,
        },
    }


def _row(payload: dict, type_code: str) -> dict:
    return next(row for row in payload["rows"] if row["type"] == type_code)


def _official_html(type_code: str, code: str, *, sale_start="01.12.2026", sale_end="31.12.2026") -> str:
    _, category, rate, margin, fee, _ = OFFER_VALUES[type_code]
    rate_pl = rate.replace(".", ",")
    fee_pl = fee.replace(".", ",")
    if category == "inflation_linked":
        offer = (
            f"Oprocentowanie {rate_pl}% w pierwszym rocznym okresie odsetkowym, "
            f"w kolejnych rocznych okresach odsetkowych: marża "
            f"{margin.replace('.', ',')}% + inflacja"
        )
    elif category == "fixed":
        offer = f"Oprocentowanie {rate_pl}% w skali roku, stałe przez cały okres"
    elif type_code == "ROR":
        offer = (
            f"Oprocentowanie {rate_pl}% w skali roku, w pierwszym miesięcznym "
            "okresie odsetkowym. W kolejnych miesięcznych okresach odsetkowych: "
            f"stopa referencyjna NBP+{margin.replace('.', ',')}%"
        )
    else:  # DOR official page has no numeric margin (emission letter/feed)
        offer = (
            f"Oprocentowanie {rate_pl}% Oprocentowanie w skali roku, w pierwszym, "
            "miesięcznym okresie odsetkowym. Oprocentowanie zmienne ? W kolejnych "
            "okresach odsetkowych wyznaczane na podstawie stopy referencyjnej NBP "
            "i marży wskazanej w Liście emisyjnym."
        )
    fee_html = (
        "<p>Wcześniejsze zakończenie oszczędzania: opłata wynosi "
        f"{fee_pl} zł od każdej obligacji.</p>"
    )
    return (
        f"<html><body><h1>Obligacje</h1><p>Seria {code}</p><p>{offer}</p>"
        f"<p>Okres oprocentowania: {sale_start}-{sale_end}</p>"
        f"<p>Warunki sprzedaży: Sprzedaż: {sale_start} - {sale_end}</p>"
        + fee_html
        + "<p>Cena sprzedaży jednej obligacji: 100,00 zł</p></body></html>"
    )


def _community_json(overrides: dict | None = None) -> str:
    data = {}
    for _type_code, (code, _, rate, margin, fee, _) in OFFER_VALUES.items():
        data[code] = {
            "list": "https://example.test/list.pdf",
            "r1": float(rate),
            "marza": float(margin) if margin is not None else 0.0,
            "oplata": float(fee),
            "sprzedaz": MONTH,
        }
    for code, patch in (overrides or {}).items():
        data.setdefault(code, {}).update(patch)
    return json.dumps(data)


def _nbp_xml(ref: str = "3,75", date_str: str = "2026-03-05") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<stopy_procentowe data_publikacji="{date_str}">'
        "<tabela><pozycja id=\"ref\" oprocentowanie=\""
        f'{ref}" obowiazuje_od="{date_str}" /></tabela></stopy_procentowe>'
    )


def _gus_csv(*, yoy_value: str = "103,1", year: str = "2026", month: str = "11") -> str:
    return (
        "Nazwa zmiennej;Jednostka terytorialna;Sposób prezentacji;Rok;Miesiąc;Wartość;Flaga;;\r\n"
        "Wskaźnik cen;Polska;Grudzień poprzedniego roku = 100;2026;11;110,0;;\r\n"
        "Wskaźnik cen;Polska;Analogiczny miesiąc poprzedniego roku = 100;"
        f"2026;10;103,5;;\r\n"
        "Wskaźnik cen;Polska;Analogiczny miesiąc poprzedniego roku = 100;"
        f"{year};{month};{yoy_value};;\r\n"
        "Wskaźnik cen;Polska;Analogiczny miesiąc poprzedniego roku = 100;"
        "2026;12;;;;\r\n"
    )


def _mock_client(
    *,
    official_fail: set[str] | None = None,
    community_override: str | None = None,
    gus_text: str | None = None,
    nbp_text: str | None = None,
    official_override: dict[str, str] | None = None,
) -> httpx.Client:
    official_fail = official_fail or set()
    official_override = official_override or {}
    gus_text = gus_text if gus_text is not None else _gus_csv()
    nbp_text = nbp_text if nbp_text is not None else _nbp_xml()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        accept = request.headers.get("accept", "")
        if url == NBP_REF_URL and "application/xml" in accept:
            return httpx.Response(406, text="not acceptable")
        if url == NBP_REF_URL:
            return httpx.Response(200, content=nbp_text.encode("utf-8"))
        if url == GUS_CPI_URL:
            return httpx.Response(200, content=gus_text.encode("cp1250"))
        if url == COMMUNITY_CACHE_URL:
            return httpx.Response(
                200, content=(community_override or _community_json()).encode("utf-8")
            )
        for type_code, slug in OFFICIAL_SLUGS.items():
            if url.endswith(slug):
                if type_code in official_fail:
                    return httpx.Response(503, text="unavailable")
                code = OFFER_VALUES[type_code][0]
                html = official_override.get(
                    type_code, _official_html(type_code, code)
                )
                return httpx.Response(200, text=html)
        return httpx.Response(404, text="not found")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_all_eight_types_states_categories_spreads_and_no_ranking():
    payload = evaluate_bond_note(_inputs(), now=NOW)
    assert payload["suppressed"] is False
    assert payload["offer_month"] == MONTH
    assert [row["type"] for row in payload["rows"]] == list(TYPES)
    assert payload["rows"][0]["code"] == "EDO1236"

    edo = _row(payload, "EDO")
    assert edo["category"] == "inflation_linked"
    assert edo["state"] == "review_candidate"
    assert edo["spread_ref_pp"] == "1.60"  # 5.35 - 3.75
    assert edo["spread_cpi_pp"] == "2.25"  # 5.35 - 3.10
    assert edo["benchmark_spread_pp"] == "2.25"
    assert edo["margin"] == "2.00"
    assert edo["early_redemption_fee"] == "3.00"
    assert edo["tenor_months"] == 120

    for ticker in ("COI", "ROS", "ROD", "TOS"):
        assert _row(payload, ticker)["state"] == "review_candidate"
    ots = _row(payload, "OTS")
    assert ots["state"] == "no_clear_case"
    assert ots["reason_code"] == "spread_below_min"
    assert ots["spread_ref_pp"] == "-1.75"  # 2.00 - 3.75
    assert _row(payload, "ROR")["state"] == "no_clear_case"
    assert _row(payload, "ROR")["reason_code"] == "margin_below_min"
    assert _row(payload, "DOR")["state"] == "no_clear_case"
    assert _row(payload, "DOR")["reason_code"] == "margin_below_min"

    text_en = payload["rendered"]["en"]
    assert "Treasury savings bonds — screening note" in text_en
    assert "Review candidate (first-period data)" in text_en
    assert "No clear case on current first-period data" in text_en
    assert "best" not in text_en.lower() and "top pick" not in text_en.lower()
    # Margin is a component, never folded into a numeric total/yield.
    assert "CPI yoy + margin" in text_en
    assert "yield" not in text_en.lower()
    assert "5.35%" in text_en and "3.10%" in text_en
    assert DISCLAIMER["en"] in text_en
    assert DISCLAIMER["pl"] in payload["rendered"]["pl"]
    assert payload["rows"][0]["downside"]["en"].startswith(
        "After the first period the rate resets to CPI yoy + margin"
    )
    assert "NBP reference rate" in _row(payload, "ROR")["downside"]["en"]
    assert "Fixed only for the stated first period/tenor" in _row(payload, "TOS")["downside"]["en"]


def test_negative_real_spread_and_margin_rules_numeric_reasons():
    types = {t: _type_entry(t) for t in TYPES}
    types["COI"] = _type_entry("COI", first_rate="2.00")  # 2.00 - 3.10 = -1.10
    types["DOR"] = _type_entry("DOR", first_rate="4.50", margin="0.70")  # passes
    payload = evaluate_bond_note(_inputs(types=types), now=NOW)
    coi = _row(payload, "COI")
    assert coi["state"] == "no_clear_case"
    assert coi["reason_code"] == "spread_below_min"
    assert coi["spread_cpi_pp"] == "-1.10"
    assert "-1.10" in coi["rationale"]["en"]
    assert "below the minimum +0.25 pp" in coi["rationale"]["en"]
    assert _row(payload, "DOR")["state"] == "review_candidate"

    # Boundary: spread exactly MIN_SPREAD_PP passes; margin exactly min passes.
    types2 = {t: _type_entry(t) for t in TYPES}
    types2["ROR"] = _type_entry("ROR", first_rate="4.00", margin="0.50")
    payload2 = evaluate_bond_note(_inputs(types=types2), now=NOW)
    assert _row(payload2, "ROR")["state"] == "review_candidate"
    assert MIN_SPREAD_PP == Decimal("0.25")
    assert MIN_MARGIN_PP == Decimal("0.50")


def test_locked_fee_rule_exception_and_low_fee_disclosure():
    types = {t: _type_entry(t) for t in TYPES}
    # OTS fee 99.99 locked; maturity 2027-03-01 is within 6 months of 2026-12-31.
    assert LOCKED_FEE_PLN == Decimal("50.00")
    assert _row(evaluate_bond_note(_inputs(types=types), now=NOW), "OTS")["state"] == "no_clear_case"
    # Push maturity outside 6 months and give a passing rate -> locked rule wins.
    types["OTS"] = _type_entry(
        "OTS", code="OTS0328", first_rate="9.00", fee="99.99", category="fixed"
    )
    payload = evaluate_bond_note(_inputs(types=types), now=NOW)
    ots = _row(payload, "OTS")
    assert ots["state"] == "no_clear_case"
    assert ots["reason_code"] == "early_redemption_prohibitive"
    assert "99.99" in ots["rationale"]["en"]
    # Low fee disclosed, not gating -> review still allowed.
    types["OTS"] = _type_entry(
        "OTS", code="OTS0327", first_rate="9.00", fee="3.00", category="fixed"
    )
    payload2 = evaluate_bond_note(_inputs(types=types), now=NOW)
    ots2 = _row(payload2, "OTS")
    assert ots2["state"] == "review_candidate"
    assert "3.00 PLN" in ots2["downside"]["en"]


def test_stale_offer_month_suppressed_and_never_emitted():
    stale = evaluate_bond_note(_inputs(offer_month="2026-11"), now=NOW)
    assert stale["suppressed"] is True
    assert stale["reason_code"] == "offer_stale"
    assert stale["rows"] == []
    assert stale["rendered"] == {"en": "", "pl": ""}
    assert store_bond_note_for_test(stale) == {"stored": False, "changed": False}


def store_bond_note_for_test(payload):
    # helper uses in-memory DB for suppressed payload no-op
    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        return store_bond_note(conn, payload, now=NOW)
    finally:
        conn.close()


def test_missing_and_stale_cpi_only_inflation_rows_insufficient():
    payload_missing = evaluate_bond_note(_inputs(cpi=None), now=NOW)
    assert payload_missing["suppressed"] is False
    for t in ("EDO", "COI", "ROS", "ROD"):
        row = _row(payload_missing, t)
        assert row["state"] == "insufficient_data"
        assert row["reason_code"] == "cpi_missing"
        assert row["spread_cpi_pp"] is None
        assert row["spread_ref_pp"] is not None
    assert _row(payload_missing, "TOS")["state"] == "review_candidate"

    stale = evaluate_bond_note(_inputs(cpi={"yoy": "3.1", "month": "2026-09"}), now=NOW)
    for t in ("EDO", "COI", "ROS", "ROD"):
        row = _row(stale, t)
        assert row["state"] == "insufficient_data"
        assert row["reason_code"] == "cpi_stale"
        assert row["spread_cpi_pp"] is None
        assert "2026-09" in row["rationale"]["en"]
    assert _row(stale, "TOS")["state"] == "review_candidate"

    two_months = evaluate_bond_note(_inputs(cpi={"yoy": "3.1", "month": "2026-10"}), now=NOW)
    assert _row(two_months, "EDO")["state"] == "review_candidate"


def test_missing_nbp_ref_blocks_ref_dependent_rows_only():
    payload = evaluate_bond_note(_inputs(nbp_ref=None), now=NOW)
    assert payload["suppressed"] is False
    for t in ("TOS", "OTS", "ROR", "DOR"):
        row = _row(payload, t)
        assert row["state"] == "insufficient_data"
        assert row["reason_code"] == "nbp_missing"
        assert row["spread_ref_pp"] is None
    assert _row(payload, "EDO")["state"] == "review_candidate"
    assert "NBP reference rate: unavailable" in payload["rendered"]["en"]
    # Insufficient rows must not render cross-benchmark spreads.
    tos_block = payload["rendered"]["en"].split("TOS1229")[1].split("- **OTS")[0]
    assert "Spread vs" not in tos_block
    assert "Spread vs NBP ref" not in payload["rendered"]["en"].split("TOS1229")[1].split("- **OTS")[0]
    # Review rows render only their own category benchmark.
    edo_block = payload["rendered"]["en"].split("EDO1236")[1].split("- **COI")[0]
    assert "Spread vs CPI yoy" in edo_block
    assert "Spread vs NBP ref" not in edo_block


def test_partial_missing_fields_conflict_sale_window_and_all_insufficient():
    types = {t: _type_entry(t) for t in TYPES}
    types["EDO"] = _type_entry("EDO")
    types["EDO"]["early_redemption_fee"] = None
    types["COI"] = _type_entry("COI", conflicts=["first_rate"])
    types["ROS"] = _type_entry("ROS", sale_end="2026-11-30")  # closed
    types["ROD"] = _type_entry("ROD")
    types["ROD"]["sale_window"] = None  # unknown

    payload = evaluate_bond_note(_inputs(types=types), now=NOW)
    edo = _row(payload, "EDO")
    assert edo["state"] == "insufficient_data"
    assert edo["reason_code"] == "missing_fields"
    assert "early_redemption_fee" in edo["missing_fields"]
    assert "early-redemption fee" in edo["rationale"]["en"]
    coi = _row(payload, "COI")
    assert coi["state"] == "insufficient_data"
    assert coi["reason_code"] == "source_conflict"
    assert "disagree" in coi["rationale"]["en"]
    ros = _row(payload, "ROS")
    assert ros["state"] == "no_clear_case"
    assert ros["reason_code"] == "sale_window_closed"
    rod = _row(payload, "ROD")
    assert rod["state"] == "insufficient_data"
    assert "sale_window" in rod["missing_fields"]
    # Other rows still evaluated.
    assert _row(payload, "TOS")["state"] == "review_candidate"

    all_missing = {
        t: {
            "code": None,
            "category": None,
            "first_rate": None,
            "margin": None,
            "early_redemption_fee": None,
            "sale_window": None,
            "maturity_date": None,
            "tenor_months": None,
            "source": "unavailable",
            "conflicts": [],
        }
        for t in TYPES
    }
    suppressed = evaluate_bond_note(_inputs(types=all_missing), now=NOW)
    assert suppressed["suppressed"] is True
    assert suppressed["reason_code"] == "no_evaluable_rows"


def test_forbidden_wording_lint_and_required_disclaimer():
    payload = evaluate_bond_note(_inputs(), now=NOW)
    blob = payload["rendered"]["en"] + "\n" + payload["rendered"]["pl"]
    for row in payload["rows"]:
        blob += "\n" + row["rationale"]["en"] + "\n" + row["rationale"]["pl"]
        blob += "\n" + row["downside"]["en"] + "\n" + row["downside"]["pl"]
    forbidden = [
        r"\bbuy\b",
        r"\bsell\b",
        r"\bshould\b",
        r"\brecommend\b",
        r"\brecommendation\b",
        r"\byield\b",
        r"\bforecast\b",
        r"\bexpected\b",
        r"\breturns?\b",
        r"\bsafe\b",
        r"\bguaranteed?\b",
        r"\bkup\b",
        r"\bkupno\b",
        r"\bsprzedaj\b",
        r"\btramwaj\b",
        r"\bpolecam\b",
        r"\brekomenduj\b",
        r"\bpowinieneś\b",
        r"\bprognoz\w*",
        r"stopa zwrotu",
        r"pewny zysk",
        r"beats inflation",
        r"real return",
        r"\bBelka\b",
        r"\bpodatek\b",
        r"\bIKE\b",
        r"\bIKZE\b",
        r"\bOKI\b",
    ]
    for pattern in forbidden:
        assert re.search(pattern, blob, re.IGNORECASE) is None, pattern
    assert "not investment or tax advice" in payload["rendered"]["en"]
    assert "to nie porada inwestycyjna ani podatkowa" in payload["rendered"]["pl"]
    assert "no secondary-market price" in payload["rendered"]["en"]
    assert "nie mają ceny rynku wtórnego" in payload["rendered"]["pl"]


def test_determinism_hash_and_store_idempotency(tmp_path):
    conn = _conn(tmp_path)
    try:
        first = evaluate_bond_note(_inputs(), now=NOW)
        second = evaluate_bond_note(_inputs(), now=NOW)
        assert first["content_hash"] == second["content_hash"]
        assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(
            second, sort_keys=True, ensure_ascii=False
        )
        assert len(first["content_hash"]) == 64
        stored1 = store_bond_note(conn, first, now=NOW)
        assert stored1 == {"stored": True, "changed": True}
        stored2 = store_bond_note(conn, second, now=NOW)
        assert stored2 == {"stored": False, "changed": False}
        assert conn.execute("SELECT COUNT(*) AS c FROM bond_notes").fetchone()["c"] == 1

        # New CPI print changes hash and emits a new stored note.
        changed_inputs = _inputs(cpi={"yoy": "3.4", "month": "2026-11"})
        changed = evaluate_bond_note(changed_inputs, now=NOW)
        assert changed["content_hash"] != first["content_hash"]
        stored3 = store_bond_note(conn, changed, now=NOW)
        assert stored3 == {"stored": True, "changed": True}
        assert conn.execute("SELECT COUNT(*) AS c FROM bond_notes").fetchone()["c"] == 2
        latest = get_latest_bond_note(conn)
        assert latest is not None and latest["content_hash"] == changed["content_hash"]
    finally:
        conn.close()


def test_parsers_and_dual_source_build_inputs(tmp_path):
    nbp = parse_nbp_ref(_nbp_xml("3,75"))
    assert nbp == {
        "value": "3.75",
        "effective_date": "2026-03-05",
        "publication_date": "2026-03-05",
    }
    cpi = parse_gus_cpi(_gus_csv())
    assert cpi["yoy"] == "3.1"
    assert cpi["month"] == "2026-11"
    assert cpi["index"] == "103.1"
    community = parse_community_cache(_community_json())
    assert len(community) == 8
    html = _official_html("EDO", "EDO1236")
    parsed = parse_official_offer(html, "EDO", now=date(2026, 12, 31))
    assert parsed["code"] == "EDO1236"
    assert parsed["category"] == "inflation_linked"
    assert parsed["first_rate"] == "5.35"
    assert parsed["margin"] == "2"
    assert parsed["sale_window"] == {"start": "2026-12-01", "end": "2026-12-31"}
    assert parsed["maturity_date"] == "2036-12-01"
    assert parsed["tenor_months"] == 120
    dor = parse_official_offer(
        _official_html("DOR", "DOR1228"), "DOR", now=date(2026, 12, 31)
    )
    assert dor["category"] == "ref_linked"
    assert dor["margin"] is None  # numeric margin comes from community feed

    client = _mock_client()
    try:
        inputs = build_bond_inputs(client, now=NOW)
    finally:
        client.close()
    assert inputs["offer_month"] == MONTH
    assert inputs["nbp_ref"]["value"] == "3.75"
    assert inputs["cpi"]["yoy"] == "3.1"
    assert inputs["types"]["EDO"]["source"] == "official+community"
    assert inputs["types"]["DOR"]["margin"] == "0.15"  # feed fallback for margin
    assert inputs["types"]["EDO"]["early_redemption_fee"] == "3"
    assert inputs["sources"]["community_commit"] == bond_collector.COMMUNITY_COMMIT
    payload = evaluate_bond_note(inputs, now=NOW)
    assert payload["suppressed"] is False
    assert _row(payload, "DOR")["margin"] == "0.15"
    assert _row(payload, "DOR")["state"] == "no_clear_case"


def test_official_failure_falls_back_to_community_pinned_and_conflict_blocks(tmp_path):
    # ROD official fails -> community_pinned fallback for current month.
    client = _mock_client(official_fail={"ROD"})
    try:
        inputs = build_bond_inputs(client, now=NOW)
    finally:
        client.close()
    assert inputs["types"]["ROD"]["source"] == "community_pinned"
    assert inputs["types"]["ROD"]["code"] == "ROD1238"
    assert inputs["types"]["ROD"]["margin"] == "2.5"
    payload = evaluate_bond_note(inputs, now=NOW)
    rod = _row(payload, "ROD")
    assert rod["source"] == "community_pinned"
    assert rod["state"] == "review_candidate"
    assert rod["spread_cpi_pp"] == "2.50"

    # Repo vs official conflict on EDO first rate -> insufficient_data/source_conflict.
    override = _community_json({"EDO1236": {"r1": 5.5}})
    client2 = _mock_client(community_override=override)
    try:
        inputs2 = build_bond_inputs(client2, now=NOW)
    finally:
        client2.close()
    assert "first_rate" in inputs2["types"]["EDO"]["conflicts"]
    payload2 = evaluate_bond_note(inputs2, now=NOW)
    edo = _row(payload2, "EDO")
    assert edo["state"] == "insufficient_data"
    assert edo["reason_code"] == "source_conflict"
    assert _row(payload2, "TOS")["state"] == "review_candidate"


def test_build_inputs_detects_stale_offer_month(tmp_path):
    # Official pages still show December windows but "now" is January 2027.
    now_jan = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    client = _mock_client()
    try:
        inputs = build_bond_inputs(client, now=now_jan)
    finally:
        client.close()
    assert inputs["offer_month"] == "2026-12"  # derived from stale offer window
    payload = evaluate_bond_note(inputs, now=now_jan)
    assert payload["suppressed"] is True
    assert payload["reason_code"] == "offer_stale"


def test_run_bond_note_job_stores_once_and_counts(tmp_path):
    conn = _conn(tmp_path)
    try:
        client = _mock_client()
        outcome = run_bond_note(conn, client=client, now=NOW)
        assert outcome.status == "ok"
        assert outcome.counts["rows"] == 8
        assert outcome.counts["offer_month"] == MONTH
        assert outcome.counts["stored"] is True
        assert outcome.counts["changed"] is True
        assert outcome.counts["suppressed"] is False
        assert outcome.counts["states"]["review_candidate"] == 5
        assert outcome.counts["states"]["no_clear_case"] == 3
        client.close()
        assert conn.execute("SELECT COUNT(*) AS c FROM bond_notes").fetchone()["c"] == 1

        # Same inputs same day -> no duplicate note.
        client2 = _mock_client()
        outcome2 = run_bond_note(conn, client=client2, now=NOW)
        client2.close()
        assert outcome2.counts["stored"] is False
        assert outcome2.counts["changed"] is False
        assert conn.execute("SELECT COUNT(*) AS c FROM bond_notes").fetchone()["c"] == 1

        # New CPI print -> changed note stored.
        client3 = _mock_client(gus_text=_gus_csv(yoy_value="103,6"))
        outcome3 = run_bond_note(conn, client=client3, now=NOW)
        client3.close()
        assert outcome3.counts["stored"] is True
        assert outcome3.counts["changed"] is True
        assert conn.execute("SELECT COUNT(*) AS c FROM bond_notes").fetchone()["c"] == 2
    finally:
        conn.close()


def test_locked_fee_exact_boundary_and_six_month_month_length():
    assert _add_months(date(2026, 12, 31), 6) == date(2027, 6, 30)
    types = {t: _type_entry(t) for t in TYPES}
    # Exactly 50.00 fee is locked; maturity 2027-06-29 is within 6 months of 2026-12-31.
    types["OTS"] = _type_entry(
        "OTS", code="OTS0627", first_rate="9.00", fee="50.00", category="fixed"
    )
    payload = evaluate_bond_note(_inputs(types=types), now=NOW)
    ots = _row(payload, "OTS")
    assert ots["state"] == "review_candidate"  # locked fee exception applies
    # Morning: expiry one day past six months -> locked no_clear.
    types["OTS"] = _type_entry(
        "OTS", code="OTS0727", first_rate="9.00", fee="50.00", category="fixed"
    )
    payload3 = evaluate_bond_note(_inputs(types=types), now=NOW)
    assert _row(payload3, "OTS")["state"] == "no_clear_case"
    assert _row(payload3, "OTS")["reason_code"] == "early_redemption_prohibitive"
    # 49.99 fee is below the lock threshold and does not gate.
    types["OTS"] = _type_entry(
        "OTS", code="OTS0727", first_rate="9.00", fee="49.99", category="fixed"
    )
    payload4 = evaluate_bond_note(_inputs(types=types), now=NOW)
    assert _row(payload4, "OTS")["state"] == "review_candidate"


def test_official_fee_parser_current_regime_and_ots_no_fee_conflict():
    two_regimes = (
        "<html><body><p>Seria EDO1236</p>"
        "<p>Oprocentowanie 5,35% w pierwszym rocznym okresie odsetkowym, "
        "w kolejnych rocznych okresach odsetkowych: marża 2,00% + inflacja</p>"
        "<p>Sprzedaż: 01.12.2026 - 31.12.2026</p>"
        "<p>Wcześniejsze zakończenie oszczędzania. Dla emisji zakupionych do "
        "31 sierpnia 2024 r. opłata wynosi 2,00 zł od każdej obligacji "
        "dziesięcioletniej. Dla emisji zakupionych od 1 września 2024 r. "
        "opłata wynosi 3,00 zł od każdej obligacji dziesięcioletniej.</p>"
        "</body></html>"
    )
    parsed = parse_official_offer(two_regimes, "EDO", now=date(2026, 12, 31))
    assert parsed["early_redemption_fee"] == "3"

    no_fee = (
        "<html><body><p>Seria OTS0327</p>"
        "<p>Oprocentowanie 2,00% w skali roku, stałe przez cały okres</p>"
        "<p>Sprzedaż: 01.12.2026 - 31.12.2026</p>"
        "<p>Wcześniejsze zakończenie oszczędzania: klient może to zrobić bez "
        "żadnych opłat.</p></body></html>"
    )
    assert parse_official_offer(no_fee, "OTS", now=date(2026, 12, 31))[
        "early_redemption_fee"
    ] == "0"

    # Build with no-fee OTS official page vs community 99.99 -> source_conflict.
    client = _mock_client(official_override={"OTS": no_fee})
    try:
        inputs = build_bond_inputs(client, now=NOW)
    finally:
        client.close()
    assert "early_redemption_fee" in inputs["types"]["OTS"]["conflicts"]
    payload = evaluate_bond_note(inputs, now=NOW)
    ots = _row(payload, "OTS")
    assert ots["state"] == "insufficient_data"
    assert ots["reason_code"] == "source_conflict"


def test_offer_month_tie_prefers_current_month():
    # Four pages still December, four January; now is January -> current month wins tie.
    jan_types = {"EDO", "COI", "ROS", "ROD"}
    override = {
        t: _official_html(t, OFFER_VALUES[t][0], sale_start="01.01.2027", sale_end="31.01.2027")
        for t in jan_types
    }
    now_jan = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    client = _mock_client(official_override=override)
    try:
        inputs = build_bond_inputs(client, now=now_jan)
    finally:
        client.close()
    assert inputs["offer_month"] == "2027-01"


def test_default_http_headers_avoid_nbp_406():
    assert HTTP_HEADERS["Accept"] == "*/*"
    assert "application/xml" not in HTTP_HEADERS["Accept"]
    # The mock NBP host returns 406 for application/xml; shipped headers get 200.
    client = _mock_client()
    try:
        response = client.get(
            NBP_REF_URL,
            headers={"Accept": "application/xml"},
        )
        assert response.status_code == 406
        ok = client.get(NBP_REF_URL, headers=HTTP_HEADERS)
        assert ok.status_code == 200
    finally:
        client.close()


def test_bond_note_job_registered():
    jobs = default_jobs()
    spec = jobs["bond_note"]
    assert spec.func is bond_collector.bond_note_job
    trigger = build_trigger(spec)
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "7"
    assert fields["minute"] == "0"
    assert trigger.jitter == 300
    assert str(trigger.timezone) == "Europe/Warsaw"


def test_composer_bonds_section_current_and_stale(tmp_path):
    conn = _conn(tmp_path)
    try:
        payload = evaluate_bond_note(_inputs(), now=NOW)
        store_bond_note(conn, payload, now=NOW)
        outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=NOW, language="en"
        )
        assert outcome.status == "ok"
        row = conn.execute(
            "SELECT * FROM briefings WHERE date='2026-12-31' AND channel='bonds'"
        ).fetchone()
        assert row["status"] == "composed"
        data = json.loads(row["payload_json"])
        assert "Offer month: 2026-12." in data["text"]
        assert data["text"].count("**Bonds**") == 1
        assert "EDO1236" in data["text"]
        assert DISCLAIMER["en"] in data["text"]
        assert "#34" not in data["text"] and "Phase" not in data["text"]
        # January compose must not re-emit December note: degraded reason.
        outcome2 = composer.compose_briefing(
            conn,
            day=date(2027, 1, 2),
            now=datetime(2027, 1, 2, 10, 0, tzinfo=UTC),
            language="en",
        )
        assert outcome2.status in {"ok", "partial"}
        row2 = conn.execute(
            "SELECT * FROM briefings WHERE date='2027-01-02' AND channel='bonds'"
        ).fetchone()
        assert row2["status"] == "empty"
        assert "No current treasury bond screening note" in row2["reason_if_empty"]
    finally:
        conn.close()
