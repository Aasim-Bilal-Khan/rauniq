"""Tests for pure analytics tools and zero PII leakage."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tools
from data_store import DataStore


def test_merchant_stats_revenue_matches_raw_sum() -> None:
    store = DataStore()
    mid = "m01"
    period_days = 30
    start = (date.today() - timedelta(days=period_days - 1)).isoformat()
    end = date.today().isoformat()
    expected_rev = sum(
        r["bill_amount"]
        for r in store.redemptions
        if r["merchant_id"] == mid and start <= r["date"] <= end
    )
    stats = tools.merchant_stats(mid, period_days=period_days, store=store)
    assert stats["revenue_pkr"] == expected_rev


def test_customer_segments_and_find_audience_match_raw_count() -> None:
    store = DataStore()
    mid = "m01"
    cutoff_30 = (date.today() - timedelta(days=30)).isoformat()

    visits: dict[str, list[dict]] = defaultdict(list)
    for r in store.redemptions:
        if r["merchant_id"] == mid:
            visits[r["customer_id"]].append(r)

    expected_new = sum(1 for rows in visits.values() if min(r["date"] for r in rows) >= cutoff_30)
    expected_regular = sum(1 for rows in visits.values() if len(rows) >= 3 and max(r["date"] for r in rows) >= cutoff_30)
    expected_lapsed = sum(1 for rows in visits.values() if len(rows) >= 3 and max(r["date"] for r in rows) < cutoff_30)

    segs = tools.customer_segments(mid, store=store)["segments"]
    if expected_new >= 5:
        assert segs["new"]["count"] == expected_new
    else:
        assert segs["new"]["count"] == "fewer than 5"
    assert segs["regular"]["count"] == expected_regular
    assert segs["lapsed"]["count"] == expected_lapsed

    aud = tools.find_audience(mid, "win_back", store=store)
    assert aud["size"] == expected_lapsed
    assert "member_ids" not in aud
    assert tools.SEGMENTS[aud["segment_id"]]["raw_size"] == expected_lapsed


def test_partner_match_excludes_same_category_and_other_city() -> None:
    store = DataStore()
    for m in store.merchants:
        res = tools.partner_match(m["id"], store=store)
        for partner in res["partners"]:
            p_rec = store.get_merchant(partner["partner_id"])
            assert p_rec is not None
            assert p_rec["category"] != m["category"]
            assert p_rec["city"] == m["city"]


def test_no_tool_output_contains_customer_names_or_ids() -> None:
    store = DataStore()
    mid = "m01"
    aud = tools.find_audience(mid, "win_back", store=store)
    partner = tools.partner_match(mid, store=store)["partners"][0]["partner_id"]

    outputs = [
        tools.get_opportunities(mid, store=store),
        tools.merchant_stats(mid, store=store),
        tools.customer_segments(mid, store=store),
        tools.compare_to_area(mid, store=store),
        aud,
        tools.partner_match(mid, store=store),
        tools.forecast_campaign(mid, aud["segment_id"], "percent_off", 20, store=store),
        tools.propose_campaign(
            merchant_id=mid,
            segment_id=aud["segment_id"],
            offer_type="percent_off",
            value=20,
            min_bill=2000,
            message_en="Come back to Savour Karahi House for 20% off your next meal!",
            message_roman_urdu="Savour Karahi House wapas aayein, agle bill par 20% off paayein!",
            partner_merchant_id=partner,
            store=store,
        ),
    ]

    blob = json.dumps(outputs)
    for cust in store.customers:
        assert cust["name"] not in blob, f"Leaked customer name: {cust['name']}"
        assert f'"{cust["id"]}"' not in blob, f"Leaked customer id: {cust['id']}"
