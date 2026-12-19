"""Tests for seeded patterns in the generated mock data."""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data_store import DataStore


def test_seeded_slow_lunch_merchants() -> None:
    store = DataStore()
    slow_count = 0
    for m in store.merchants:
        if m["category"] not in ("restaurant", "cafe"):
            continue
        tue_wed = 0
        other = 0
        for r in store.redemptions:
            if r["merchant_id"] != m["id"]:
                continue
            h = int(r["time"].split(":")[0])
            if not (12 <= h < 15):
                continue
            wd = date.fromisoformat(r["date"]).weekday()
            if wd in (1, 2):
                tue_wed += 1
            else:
                other += 1
        avg_tw = tue_wed / 2.0
        avg_other = other / 5.0
        if avg_other > 0 and avg_tw <= avg_other * 0.5:
            slow_count += 1
    assert slow_count >= 5, f"Expected >= 5 slow Tue/Wed lunch merchants, got {slow_count}"


def test_every_merchant_has_at_least_15_lapsed_regulars() -> None:
    store = DataStore()
    cutoff_30 = (date.today() - timedelta(days=30)).isoformat()
    for m in store.merchants:
        visits: dict[str, list[str]] = defaultdict(list)
        for r in store.redemptions:
            if r["merchant_id"] == m["id"]:
                visits[r["customer_id"]].append(r["date"])
        lapsed = sum(1 for ds in visits.values() if len(ds) >= 3 and max(ds) < cutoff_30)
        assert lapsed >= 15, f"{m['id']} has only {lapsed} lapsed regulars"


def test_partner_overlap_seeded_pairs() -> None:
    store = DataStore()
    cust_by_id = {c["id"]: c for c in store.customers}
    pairs = [("m01", "m17", "beauty"), ("m02", "m18", "beauty"), ("m03", "m19", "beauty"), ("m11", "m27", "fitness")]
    for m_a, m_b, interest in pairs:
        va = {r["customer_id"] for r in store.redemptions if r["merchant_id"] == m_a}
        vb = {r["customer_id"] for r in store.redemptions if r["merchant_id"] == m_b}
        assert len(va & vb) >= 25
        untapped = sum(1 for cid in (va - vb) if interest in cust_by_id[cid]["interests"])
        assert untapped >= 20
