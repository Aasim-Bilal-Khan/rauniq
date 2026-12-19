"""Pure analytics tools for Rauniq. No LLM calls are made in this module."""

from __future__ import annotations

import math
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from data_store import DataStore, get_store
from guards import k_anon, validate_messages, validate_offer

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CATEGORY_INTEREST = {
    "restaurant": "food",
    "cafe": "coffee",
    "salon": "beauty",
    "retail": "fashion",
    "fitness": "fitness",
}

STRENGTH_MULTIPLIERS = {
    "bogo": 1.35,
    "free_item": 1.15,
}
PERCENT_OFF_POINTS = [(10, 0.90), (20, 1.05), (30, 1.20), (40, 1.30), (50, 1.40)]

SEGMENT_MULTIPLIERS = {
    "win_back": 0.80,
    "fill_slow_slot": 0.90,
    "new_customers": 0.60,
    "upsell": 1.00,
}

# Server-side in-memory stores. Member lists in SEGMENTS are NEVER returned to the model or client.
SEGMENTS: dict[str, dict[str, Any]] = {}
DRAFTS: dict[str, dict[str, Any]] = {}


def _today(store: DataStore) -> date:
    """Return today's date (anchored cleanly to system today)."""
    return date.today()


def _parse_open_hours(open_hours: str) -> tuple[int, int]:
    """Parse 'HH:MM-HH:MM' into (open_hour, close_hour)."""
    start_s, end_s = open_hours.split("-")
    return int(start_s.split(":")[0]), int(end_s.split(":")[0])


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance between two coordinates in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _ordinal(n: int) -> str:
    """Format a positive integer as an ordinal string (1st, 2nd, 3rd, ...)."""
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _interpolate_percent_strength(value: float) -> float:
    """Linearly interpolate strength multiplier for percent_off offers."""
    if value <= PERCENT_OFF_POINTS[0][0]:
        return PERCENT_OFF_POINTS[0][1]
    if value >= PERCENT_OFF_POINTS[-1][0]:
        return PERCENT_OFF_POINTS[-1][1]
    for (x0, y0), (x1, y1) in zip(PERCENT_OFF_POINTS, PERCENT_OFF_POINTS[1:]):
        if x0 <= value <= x1:
            t = (value - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return 1.0


def _offer_strength(offer_type: str, value: float) -> float:
    """Return forecast strength multiplier for an offer."""
    if offer_type == "percent_off":
        return _interpolate_percent_strength(float(value))
    return STRENGTH_MULTIPLIERS.get(offer_type, 1.0)


def _summarize_customers(
    customer_ids: list[str],
    bills: list[int],
    cust_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Build privacy-safe segment stats with k-anonymized counts."""
    tier_counts: dict[str, int] = {"classic": 0, "gold": 0, "platinum": 0}
    interest_counts: Counter[str] = Counter()
    area_counts: Counter[str] = Counter()

    for cid in customer_ids:
        cust = cust_by_id.get(cid)
        if not cust:
            continue
        tier_counts[cust["membership_tier"]] = tier_counts.get(cust["membership_tier"], 0) + 1
        for interest in cust.get("interests", []):
            interest_counts[interest] += 1
        area_counts[cust["area"]] += 1

    avg_bill = int(round(sum(bills) / len(bills))) if bills else 0
    return {
        "count": k_anon(len(customer_ids)),
        "avg_bill_pkr": avg_bill,
        "tier_breakdown": {t: k_anon(v) for t, v in tier_counts.items()},
        "top_interests": [
            {"interest": name, "count": k_anon(cnt)} for name, cnt in interest_counts.most_common(3)
        ],
        "top_areas": [
            {"area": name, "count": k_anon(cnt)} for name, cnt in area_counts.most_common(3)
        ],
    }


def _merchant_stats_raw(
    merchant: dict[str, Any],
    store: DataStore,
    period_days: int = 30,
) -> dict[str, Any]:
    """Compute raw (unmasked) merchant stats for internal calculations."""
    period_days = max(7, min(120, int(period_days)))
    today = _today(store)
    curr_start = (today - timedelta(days=period_days - 1)).isoformat()
    curr_end = today.isoformat()
    prev_end = (today - timedelta(days=period_days)).isoformat()
    prev_start = (today - timedelta(days=(2 * period_days) - 1)).isoformat()

    open_h, close_h = _parse_open_hours(merchant["open_hours"])
    rows = [r for r in store.redemptions if r["merchant_id"] == merchant["id"]]
    curr = [r for r in rows if curr_start <= r["date"] <= curr_end]
    prev = [r for r in rows if prev_start <= r["date"] <= prev_end]

    revenue = sum(r["bill_amount"] for r in curr)
    total_saved = sum(r["saved_amount"] for r in curr)
    avg_bill = int(round(revenue / len(curr))) if curr else int(merchant["avg_bill_pkr"])
    visit_counts = Counter(r["customer_id"] for r in curr)
    unique_customers = len(visit_counts)
    repeat_customers = sum(1 for c in visit_counts.values() if c >= 2)
    repeat_rate = round(repeat_customers / unique_customers, 3) if unique_customers else 0.0

    by_weekday = {d: 0 for d in WEEKDAYS}
    by_hour = {f"{h:02d}": 0 for h in range(open_h, close_h)}
    slot_counts: dict[tuple[str, int], int] = {
        (d, h): 0 for d in WEEKDAYS for h in range(open_h, close_h)
    }

    for r in curr:
        wd = WEEKDAYS[date.fromisoformat(r["date"]).weekday()]
        hr = int(r["time"].split(":")[0])
        by_weekday[wd] += 1
        hr_key = f"{hr:02d}"
        if hr_key in by_hour:
            by_hour[hr_key] += 1
        if (wd, hr) in slot_counts:
            slot_counts[(wd, hr)] += 1

    # Also inspect full history to identify a stable busiest/slowest slot when current period is sparse.
    all_slot_counts: dict[tuple[str, int], int] = {
        (d, h): 0 for d in WEEKDAYS for h in range(open_h, close_h)
    }
    for r in rows:
        wd = WEEKDAYS[date.fromisoformat(r["date"]).weekday()]
        hr = int(r["time"].split(":")[0])
        if (wd, hr) in all_slot_counts:
            all_slot_counts[(wd, hr)] += 1

    source_slots = slot_counts if len(curr) >= 30 else all_slot_counts
    busiest_slot = max(source_slots.items(), key=lambda kv: kv[1])[0]
    slowest_slot = min(source_slots.items(), key=lambda kv: kv[1])[0]

    prev_red = len(prev)
    prev_rev = sum(r["bill_amount"] for r in prev)
    red_pct = round(((len(curr) - prev_red) / prev_red) * 100, 1) if prev_red > 0 else 0.0
    rev_pct = round(((revenue - prev_rev) / prev_rev) * 100, 1) if prev_rev > 0 else 0.0

    return {
        "merchant_id": merchant["id"],
        "period_days": period_days,
        "redemptions": len(curr),
        "revenue_pkr": revenue,
        "avg_bill_pkr": avg_bill,
        "unique_customers": unique_customers,
        "repeat_rate": repeat_rate,
        "total_saved_pkr": total_saved,
        "by_weekday": by_weekday,
        "by_hour": by_hour,
        "busiest": {"day": busiest_slot[0], "hour": busiest_slot[1]},
        "slowest": {"day": slowest_slot[0], "hour": slowest_slot[1]},
        "change_vs_previous_period": {
            "redemptions_pct": red_pct,
            "revenue_pct": rev_pct,
        },
    }


def merchant_stats(merchant_id: str, period_days: int = 30, store: DataStore | None = None) -> dict[str, Any]:
    """Return KPIs, weekday/hour breakdowns, and period-over-period change."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    raw = _merchant_stats_raw(merchant, active_store, period_days=period_days)
    return {
        "merchant_id": raw["merchant_id"],
        "period_days": raw["period_days"],
        "redemptions": k_anon(raw["redemptions"]),
        "revenue_pkr": raw["revenue_pkr"],
        "avg_bill_pkr": raw["avg_bill_pkr"],
        "unique_customers": k_anon(raw["unique_customers"]),
        "repeat_rate": raw["repeat_rate"],
        "total_saved_pkr": raw["total_saved_pkr"],
        "by_weekday": {d: k_anon(v) for d, v in raw["by_weekday"].items()},
        "by_hour": {h: k_anon(v) for h, v in raw["by_hour"].items()},
        "busiest": raw["busiest"],
        "slowest": raw["slowest"],
        "change_vs_previous_period": raw["change_vs_previous_period"],
    }


def _segment_members_raw(merchant_id: str, store: DataStore) -> dict[str, tuple[list[str], list[int]]]:
    """Compute exact customer_id lists and bill lists for all 4 merchant segments."""
    cutoff_30 = (_today(store) - timedelta(days=30)).isoformat()
    visits_by_cust: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in store.redemptions:
        if r["merchant_id"] == merchant_id:
            visits_by_cust[r["customer_id"]].append(r)

    new_ids, new_bills = [], []
    reg_ids, reg_bills = [], []
    lap_ids, lap_bills = [], []
    spend_list: list[tuple[str, int, list[int]]] = []

    for cid, rows in visits_by_cust.items():
        dates = [r["date"] for r in rows]
        bills = [r["bill_amount"] for r in rows]
        first_d = min(dates)
        last_d = max(dates)
        spend_list.append((cid, sum(bills), bills))

        if first_d >= cutoff_30:
            new_ids.append(cid)
            new_bills.extend(bills)
        if len(rows) >= 3 and last_d >= cutoff_30:
            reg_ids.append(cid)
            reg_bills.extend(bills)
        if len(rows) >= 3 and last_d < cutoff_30:
            lap_ids.append(cid)
            lap_bills.extend(bills)

    spend_list.sort(key=lambda item: item[1], reverse=True)
    top_n = max(1, math.ceil(len(spend_list) * 0.20)) if spend_list else 0
    big_ids = [item[0] for item in spend_list[:top_n]]
    big_bills = [b for item in spend_list[:top_n] for b in item[2]]

    return {
        "new": (new_ids, new_bills),
        "regular": (reg_ids, reg_bills),
        "lapsed": (lap_ids, lap_bills),
        "big_spenders": (big_ids, big_bills),
    }


def customer_segments(merchant_id: str, store: DataStore | None = None) -> dict[str, Any]:
    """Return aggregated metrics for new, regular, lapsed, and big_spenders segments."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    cust_by_id = {c["id"]: c for c in active_store.customers}
    raw_segments = _segment_members_raw(merchant_id, active_store)
    return {
        "merchant_id": merchant_id,
        "segments": {
            name: _summarize_customers(cids, bills, cust_by_id)
            for name, (cids, bills) in raw_segments.items()
        },
    }


def compare_to_area(merchant_id: str, store: DataStore | None = None) -> dict[str, Any]:
    """Compare a merchant to same-category peers in the same city (last 30 days)."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    peers = [
        m for m in active_store.merchants
        if m["category"] == merchant["category"] and m["city"] == merchant["city"]
    ]
    peer_stats = [(m["id"], _merchant_stats_raw(m, active_store, period_days=30)) for m in peers]
    peer_stats.sort(key=lambda item: (item[1]["redemptions"], item[1]["revenue_pkr"]), reverse=True)

    rank_idx = next(i for i, (mid, _) in enumerate(peer_stats, start=1) if mid == merchant_id)
    mine = dict(peer_stats)[merchant_id]
    n = len(peer_stats)

    return {
        "merchant_id": merchant_id,
        "category": merchant["category"],
        "city": merchant["city"],
        "peer_count": k_anon(n),
        "merchant": {
            "redemptions_30d": k_anon(mine["redemptions"]),
            "avg_bill_pkr": mine["avg_bill_pkr"],
            "repeat_rate": mine["repeat_rate"],
        },
        "city_category_avg": {
            "redemptions_30d": k_anon(int(round(sum(s["redemptions"] for _, s in peer_stats) / n))),
            "avg_bill_pkr": int(round(sum(s["avg_bill_pkr"] for _, s in peer_stats) / n)),
            "repeat_rate": round(sum(s["repeat_rate"] for _, s in peer_stats) / n, 3),
        },
        "rank": f"{_ordinal(rank_idx)} of {n}",
    }


def _find_slowest_block(merchant: dict[str, Any], store: DataStore) -> tuple[str, int, int, float]:
    """Identify the slowest 3-hour window inside open hours (day, start_h, end_h, pct_below_avg)."""
    open_h, close_h = _parse_open_hours(merchant["open_hours"])
    block_len = min(3, max(1, close_h - open_h))
    rows = [r for r in store.redemptions if r["merchant_id"] == merchant["id"]]

    # Count per (weekday, hour).
    counts: dict[tuple[str, int], int] = defaultdict(int)
    for r in rows:
        wd = WEEKDAYS[date.fromisoformat(r["date"]).weekday()]
        hr = int(r["time"].split(":")[0])
        counts[(wd, hr)] += 1

    # Focus on lunch block (12-15) if inside open hours and check each weekday; else compare all 3h blocks.
    best_block = ("Tue", min(12, open_h), min(15, close_h), 0.0)
    if open_h <= 12 and close_h >= 15:
        lunch_totals = {d: sum(counts[(d, h)] for h in range(12, 15)) for d in WEEKDAYS}
        avg_lunch = sum(lunch_totals.values()) / len(WEEKDAYS)
        slow_day, slow_val = min(lunch_totals.items(), key=lambda kv: kv[1])
        if avg_lunch > 0:
            pct_below = round((1 - (slow_val / avg_lunch)) * 100, 1)
            best_block = (slow_day, 12, 15, max(0.0, pct_below))

    # Also compare all sliding 3-hour windows in case another block is even slower.
    windows: list[tuple[str, int, int, int]] = []
    for d in WEEKDAYS:
        for h in range(open_h, close_h - block_len + 1):
            total = sum(counts[(d, x)] for x in range(h, h + block_len))
            windows.append((d, h, h + block_len, total))

    if windows:
        avg_win = sum(w[3] for w in windows) / len(windows)
        min_win = min(windows, key=lambda w: w[3])
        if avg_win > 0:
            min_pct = round((1 - (min_win[3] / avg_win)) * 100, 1)
            if best_block[3] < 35.0 and min_pct > best_block[3]:
                best_block = (min_win[0], min_win[1], min_win[2], max(0.0, min_pct))
    return best_block


def _usual_visit_window(customer_ids: list[str], merchant_id: str, store: DataStore) -> dict[str, Any]:
    """Find the most common (weekday, hour) visited by a set of customers."""
    cid_set = set(customer_ids)
    # Prefer visits at this merchant; fall back to visits anywhere if none (e.g. new_customers).
    merchant_rows = [
        r for r in store.redemptions if r["merchant_id"] == merchant_id and r["customer_id"] in cid_set
    ]
    rows = merchant_rows if merchant_rows else [r for r in store.redemptions if r["customer_id"] in cid_set]
    if not rows:
        return {"day": "Tue", "hour": 13}
    day_counts = Counter(WEEKDAYS[date.fromisoformat(r["date"]).weekday()] for r in rows)
    hour_counts = Counter(int(r["time"].split(":")[0]) for r in rows)
    return {"day": day_counts.most_common(1)[0][0], "hour": hour_counts.most_common(1)[0][0]}


def _find_audience_raw(
    merchant: dict[str, Any],
    goal: str,
    store: DataStore,
    weekday: str | None = None,
    hour_start: int | None = None,
    hour_end: int | None = None,
) -> tuple[list[str], str, dict[str, Any], dict[str, Any] | None]:
    """Compute exact target member list, plain-English definition, usual window, and optional target slot."""
    mid = merchant["id"]
    cust_by_id = {c["id"]: c for c in store.customers}
    visited_here = {r["customer_id"] for r in store.redemptions if r["merchant_id"] == mid}
    target_slot: dict[str, Any] | None = None

    if goal == "fill_slow_slot":
        if weekday is None or hour_start is None or hour_end is None:
            s_day, s_start, s_end, _ = _find_slowest_block(merchant, store)
            weekday = weekday or s_day
            hour_start = s_start if hour_start is None else hour_start
            hour_end = s_end if hour_end is None else hour_end
        weekday_norm = weekday[:3].capitalize()
        free_then = set()
        for r in store.redemptions:
            r_wd = WEEKDAYS[date.fromisoformat(r["date"]).weekday()]
            r_hr = int(r["time"].split(":")[0])
            if r_wd == weekday_norm and hour_start <= r_hr < hour_end:
                free_then.add(r["customer_id"])
        members = [
            cid for cid in visited_here
            if cid in free_then and cust_by_id.get(cid, {}).get("city") == merchant["city"]
        ]
        # Keep demo audience meaningful if exact overlap is tiny.
        if len(members) < 5:
            members = [cid for cid in visited_here if cust_by_id.get(cid, {}).get("city") == merchant["city"]]
        definition = (
            f"Past {merchant['name']} customers in {merchant['city']} who are active on "
            f"{weekday_norm} {hour_start:02d}:00-{hour_end:02d}:00."
        )
        usual_window = {"day": weekday_norm, "hour": hour_start}
        target_slot = {"day": weekday_norm, "hour_start": hour_start, "hour_end": hour_end}

    elif goal == "win_back":
        raw_segs = _segment_members_raw(mid, store)
        members = raw_segs["lapsed"][0]
        definition = "Lapsed regulars with 3+ past visits and no visit in the last 30 days."
        usual_window = _usual_visit_window(members, mid, store)

    elif goal == "new_customers":
        cat_interest = CATEGORY_INTEREST[merchant["category"]]
        same_area = [
            c["id"] for c in store.customers
            if c["area"] == merchant["area"]
            and c["city"] == merchant["city"]
            and cat_interest in c["interests"]
            and c["id"] not in visited_here
        ]
        nearby_city = [
            c["id"] for c in store.customers
            if c["area"] != merchant["area"]
            and c["city"] == merchant["city"]
            and cat_interest in c["interests"]
            and c["id"] not in visited_here
        ]
        members = same_area + nearby_city
        definition = (
            f"App members in {merchant['area']} and nearby {merchant['city']} interested in "
            f"'{cat_interest}' who have never redeemed at {merchant['name']}."
        )
        usual_window = _usual_visit_window(members, mid, store)

    elif goal == "upsell":
        visits_by_cust: dict[str, list[int]] = defaultdict(list)
        for r in store.redemptions:
            if r["merchant_id"] == mid:
                visits_by_cust[r["customer_id"]].append(r["bill_amount"])
        avg_bill = merchant["avg_bill_pkr"]
        members = [
            cid for cid, bills in visits_by_cust.items()
            if len(bills) >= 2
            and cust_by_id.get(cid, {}).get("membership_tier") in ("classic", "gold")
            and (sum(bills) / len(bills)) >= avg_bill
        ]
        if len(members) < 5:
            members = [
                cid for cid, bills in visits_by_cust.items()
                if len(bills) >= 2 and cust_by_id.get(cid, {}).get("membership_tier") in ("classic", "gold")
            ]
        definition = (
            f"Classic and Gold regulars spending at or above {merchant['name']}'s "
            f"PKR {avg_bill:,} average bill."
        )
        usual_window = _usual_visit_window(members, mid, store)
    else:
        raise ValueError(f"Unknown goal '{goal}'.")

    return members, definition, usual_window, target_slot


def find_audience(
    merchant_id: str,
    goal: str,
    weekday: str | None = None,
    hour_start: int | None = None,
    hour_end: int | None = None,
    store: DataStore | None = None,
) -> dict[str, Any]:
    """Build a targeted audience segment and store its member IDs server-side only."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}
    if goal not in SEGMENT_MULTIPLIERS:
        return {"error": f"Invalid goal '{goal}'. Use one of: {', '.join(SEGMENT_MULTIPLIERS)}."}

    members, definition, usual_window, target_slot = _find_audience_raw(
        merchant, goal, active_store, weekday=weekday, hour_start=hour_start, hour_end=hour_end
    )
    cust_by_id = {c["id"]: c for c in active_store.customers}
    bills_by_cust: dict[str, list[int]] = defaultdict(list)
    for r in active_store.redemptions:
        if r["merchant_id"] == merchant_id:
            bills_by_cust[r["customer_id"]].append(r["bill_amount"])
    member_bills = [b for cid in members for b in bills_by_cust.get(cid, [])]
    summary = _summarize_customers(members, member_bills, cust_by_id)

    segment_id = f"seg_{uuid.uuid4().hex[:8]}"
    SEGMENTS[segment_id] = {
        "segment_id": segment_id,
        "merchant_id": merchant_id,
        "goal": goal,
        "definition": definition,
        "member_ids": list(members),
        "raw_size": len(members),
        "usual_visit_window": usual_window,
        "target_slot": target_slot,
    }

    return {
        "segment_id": segment_id,
        "goal": goal,
        "definition": definition,
        "size": summary["count"],
        "tier_breakdown": summary["tier_breakdown"],
        "top_interests": summary["top_interests"],
        "top_areas": summary["top_areas"],
        "usual_visit_window": usual_window,
    }


def _partner_match_raw(merchant: dict[str, Any], store: DataStore) -> list[dict[str, Any]]:
    """Score cross-category same-city partner candidates."""
    cust_by_id = {c["id"]: c for c in store.customers}
    visitors_by_merchant: dict[str, set[str]] = defaultdict(set)
    for r in store.redemptions:
        visitors_by_merchant[r["merchant_id"]].add(r["customer_id"])

    my_visitors = visitors_by_merchant.get(merchant["id"], set())
    candidates = [
        m for m in store.merchants
        if m["city"] == merchant["city"] and m["category"] != merchant["category"]
    ]
    if not candidates:
        return []

    raw_rows = []
    max_shared = 1
    for cand in candidates:
        cand_visitors = visitors_by_merchant.get(cand["id"], set())
        shared = len(my_visitors & cand_visitors)
        max_shared = max(max_shared, shared)
        dist = _haversine_km(merchant["lat"], merchant["lng"], cand["lat"], cand["lng"])
        partner_interest = CATEGORY_INTEREST[cand["category"]]
        untapped_list = [
            cid for cid in (my_visitors - cand_visitors)
            if partner_interest in cust_by_id.get(cid, {}).get("interests", [])
        ]
        interest_fit_share = (len(untapped_list) / len(my_visitors)) if my_visitors else 0.0
        raw_rows.append(
            {
                "cand": cand,
                "dist": dist,
                "shared": shared,
                "untapped": len(untapped_list),
                "interest_fit_share": interest_fit_share,
            }
        )

    scored = []
    for item in raw_rows:
        cand = item["cand"]
        dist = item["dist"]
        dist_score = 40.0 * max(0.0, 1.0 - (dist / 5.0)) if dist <= 5.0 else 0.0
        shared_score = 35.0 * (item["shared"] / max_shared) if max_shared > 0 else 0.0
        fit_score = 25.0 * min(1.0, item["interest_fit_share"] * 2.0)
        total = round(dist_score + shared_score + fit_score, 1)

        if merchant["category"] in ("restaurant", "cafe"):
            idea = f"Visit at {merchant['name']} -> 30% off at {cand['name']} within 7 days"
        else:
            idea = f"Session at {merchant['name']} -> free item or 20% off at {cand['name']} within 7 days"

        scored.append(
            {
                "partner_id": cand["id"],
                "name": cand["name"],
                "category": cand["category"],
                "area": cand["area"],
                "distance_km": round(dist, 2),
                "shared_customers_raw": item["shared"],
                "untapped_audience_raw": item["untapped"],
                "score": total,
                "score_breakdown": {
                    "distance": round(dist_score, 1),
                    "shared_customers": round(shared_score, 1),
                    "interest_fit": round(fit_score, 1),
                },
                "joint_offer_idea": idea,
            }
        )

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:2]


def partner_match(merchant_id: str, store: DataStore | None = None) -> dict[str, Any]:
    """Return top 2 cross-category nearby partner matches in the same city."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    top2 = _partner_match_raw(merchant, active_store)
    return {
        "merchant_id": merchant_id,
        "partners": [
            {
                "partner_id": p["partner_id"],
                "name": p["name"],
                "category": p["category"],
                "area": p["area"],
                "distance_km": p["distance_km"],
                "shared_customers": k_anon(p["shared_customers_raw"]),
                "untapped_audience": k_anon(p["untapped_audience_raw"]),
                "score": p["score"],
                "score_breakdown": p["score_breakdown"],
                "joint_offer_idea": p["joint_offer_idea"],
            }
            for p in top2
        ],
    }


def _compute_response_rate(
    merchant: dict[str, Any],
    offer_type: str,
    store: DataStore,
) -> tuple[float, str]:
    """Calculate clipped historical response rate (3%-35%) and source description."""
    offers_by_id = {o["id"]: o for o in store.offers}
    cutoff_30 = (_today(store) - timedelta(days=30)).isoformat()

    m_recent = [r for r in store.redemptions if r["merchant_id"] == merchant["id"] and r["date"] >= cutoff_30]
    m_active = len({r["customer_id"] for r in m_recent})
    m_typed = [r for r in m_recent if offers_by_id.get(r["offer_id"], {}).get("type") == offer_type]

    if m_active >= 10 and len(m_typed) >= 3:
        rate = len(m_typed) / m_active
        source = f"your 30-day {offer_type} rate"
    else:
        city_cat_ids = {
            m["id"] for m in store.merchants
            if m["city"] == merchant["city"] and m["category"] == merchant["category"]
        }
        c_recent = [r for r in store.redemptions if r["merchant_id"] in city_cat_ids and r["date"] >= cutoff_30]
        c_active = len({r["customer_id"] for r in c_recent})
        c_typed = [r for r in c_recent if offers_by_id.get(r["offer_id"], {}).get("type") == offer_type]
        rate = (len(c_typed) / c_active) if c_active > 0 else 0.12
        source = f"{merchant['city']} {merchant['category']} average {offer_type} rate"

    clipped = max(0.03, min(0.35, rate))
    return round(clipped, 4), source


def _estimate_saved_per_redemption(
    merchant: dict[str, Any],
    offer_type: str,
    value: float,
    store: DataStore,
) -> tuple[float, str]:
    """Estimate discount cost per redemption from history or offer parameters."""
    offers_by_id = {o["id"]: o for o in store.offers}
    typed_saved = [
        r["saved_amount"]
        for r in store.redemptions
        if r["merchant_id"] == merchant["id"] and offers_by_id.get(r["offer_id"], {}).get("type") == offer_type
    ]
    avg_bill = float(merchant["avg_bill_pkr"])
    if offer_type == "percent_off":
        est = avg_bill * (float(value) / 100.0)
        return est, f"estimated {int(value)}% of PKR {int(avg_bill):,} average bill"
    if typed_saved:
        avg_saved = sum(typed_saved) / len(typed_saved)
        return avg_saved, f"historical average saved amount for {offer_type} (PKR {int(round(avg_saved)):,})"
    fallback_ratio = 0.40 if offer_type == "bogo" else 0.20
    est = avg_bill * fallback_ratio
    return est, f"estimated {int(fallback_ratio * 100)}% of average bill for {offer_type}"


def _forecast_raw(
    merchant: dict[str, Any],
    segment_size: int,
    goal: str,
    offer_type: str,
    value: float,
    store: DataStore,
) -> dict[str, Any]:
    """Compute low/expected/high forecast dict from explicit segment size."""
    response_rate, rate_source = _compute_response_rate(merchant, offer_type, store)
    strength = _offer_strength(offer_type, value)
    seg_mult = SEGMENT_MULTIPLIERS.get(goal, 0.85)
    avg_bill = float(merchant["avg_bill_pkr"])
    unit_cost, cost_source = _estimate_saved_per_redemption(merchant, offer_type, value, store)

    exp_red = max(0.0, segment_size * response_rate * strength * seg_mult)

    def pack(mult: float) -> dict[str, int]:
        reds = max(0, int(round(exp_red * mult)))
        rev = int(round(reds * avg_bill))
        cost = int(round(reds * unit_cost))
        return {
            "redemptions": reds,
            "revenue_pkr": rev,
            "discount_cost_pkr": cost,
            "net_gain_pkr": rev - cost,
        }

    return {
        "response_rate": response_rate,
        "low": pack(0.75),
        "expected": pack(1.0),
        "high": pack(1.25),
        "assumptions": [
            f"Base response rate: {response_rate:.1%} (from {rate_source}, clipped to 3%-35%).",
            f"Offer strength multiplier: {strength:.2f}x for {offer_type}"
            + (f" ({int(value)}%)" if offer_type == "percent_off" else "") + ".",
            f"Segment multiplier: {seg_mult:.2f}x for goal '{goal}'.",
            f"Discount cost per redemption: PKR {int(round(unit_cost)):,} ({cost_source}).",
            "Low/high bands represent 0.75x and 1.25x expected redemptions.",
        ],
    }


def forecast_campaign(
    merchant_id: str,
    segment_id: str,
    offer_type: str,
    value: int = 1,
    store: DataStore | None = None,
) -> dict[str, Any]:
    """Forecast redemptions, revenue, discount cost, and net gain for a segment & offer."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    offer_err = validate_offer(offer_type, value, 0)
    if offer_err:
        return offer_err

    segment = SEGMENTS.get(segment_id)
    if not segment or segment["merchant_id"] != merchant_id:
        return {"error": f"Unknown segment_id '{segment_id}' for merchant '{merchant_id}'. Call find_audience first."}

    fc = _forecast_raw(merchant, segment["raw_size"], segment["goal"], offer_type, value, active_store)
    return {
        "merchant_id": merchant_id,
        "segment_id": segment_id,
        "offer_type": offer_type,
        "value": value,
        **fc,
    }


def _next_send_at(day_name: str, hour: int, today: date) -> str:
    """Return the next YYYY-MM-DD HH:MM matching day_name, one hour before hour."""
    target_wd = WEEKDAYS.index(day_name[:3].capitalize()) if day_name[:3].capitalize() in WEEKDAYS else 1
    days_ahead = (target_wd - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    send_date = today + timedelta(days=days_ahead)
    send_hour = max(8, min(22, hour - 1))
    return f"{send_date.isoformat()} {send_hour:02d}:00"


def propose_campaign(
    merchant_id: str,
    segment_id: str,
    offer_type: str,
    value: int,
    min_bill: int,
    message_en: str,
    message_roman_urdu: str,
    partner_merchant_id: str | None = None,
    valid_days: list[str] | None = None,
    session_id: str | None = None,
    store: DataStore | None = None,
) -> dict[str, Any]:
    """Validate and store a DRAFT campaign in memory awaiting explicit merchant approval."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    segment = SEGMENTS.get(segment_id)
    if not segment or segment["merchant_id"] != merchant_id:
        return {
            "error": f"Unknown segment_id '{segment_id}' for merchant '{merchant_id}'.",
            "fix": "Call find_audience first and pass the returned segment_id.",
        }

    offer_err = validate_offer(offer_type, value, min_bill)
    if offer_err:
        return offer_err

    msg_err = validate_messages(message_en, message_roman_urdu, valid_days=valid_days, store=active_store)
    if msg_err:
        return msg_err

    if partner_merchant_id:
        partner = active_store.get_merchant(partner_merchant_id)
        if not partner:
            return {
                "error": f"Unknown partner_merchant_id '{partner_merchant_id}'.",
                "fix": "Call partner_match and use a valid partner_id.",
            }
        if partner["id"] == merchant_id or partner["category"] == merchant["category"] or partner["city"] != merchant["city"]:
            return {
                "error": "Partner must be a different category in the same city.",
                "fix": "Choose a partner returned by partner_match.",
            }

    days = valid_days if valid_days else WEEKDAYS[:]
    target_slot = segment.get("target_slot")
    if segment["goal"] == "fill_slow_slot" and target_slot:
        send_at = _next_send_at(target_slot["day"], int(target_slot["hour_start"]), _today(active_store))
    else:
        win = segment["usual_visit_window"]
        send_at = _next_send_at(win["day"], int(win["hour"]), _today(active_store))

    forecast = _forecast_raw(merchant, segment["raw_size"], segment["goal"], offer_type, value, active_store)
    draft_id = f"drf_{uuid.uuid4().hex[:8]}"
    draft = {
        "draft_id": draft_id,
        "merchant_id": merchant_id,
        "partner_merchant_id": partner_merchant_id,
        "goal": segment["goal"],
        "segment": {
            "definition": segment["definition"],
            "size": k_anon(segment["raw_size"]),
        },
        "offer": {
            "type": offer_type,
            "value": value,
            "min_bill": int(min_bill),
            "valid_days": days,
        },
        "message_en": message_en.strip(),
        "message_roman_urdu": message_roman_urdu.strip(),
        "send_at": send_at,
        "forecast": forecast,
        "status": "draft",
        "_segment_raw_size": segment["raw_size"],
    }

    if session_id:
        DRAFTS[session_id] = draft

    # Never expose internal raw size field outside server-side storage.
    public_draft = {k: v for k, v in draft.items() if not k.startswith("_")}
    return public_draft


def get_opportunities(merchant_id: str, store: DataStore | None = None) -> dict[str, Any]:
    """Return top 3 ranked growth opportunities estimated by PKR net gain impact."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"error": f"Unknown merchant_id '{merchant_id}'."}

    candidates: list[dict[str, Any]] = []

    # 1. Slow slot
    s_day, s_start, s_end, pct_below = _find_slowest_block(merchant, active_store)
    if pct_below >= 25.0:
        slot_members, _, _, _ = _find_audience_raw(
            merchant, "fill_slow_slot", active_store, weekday=s_day, hour_start=s_start, hour_end=s_end
        )
        fc = _forecast_raw(merchant, len(slot_members), "fill_slow_slot", "bogo", 1, active_store)
        day_full = {"Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday",
                    "Fri": "Friday", "Sat": "Saturday", "Sun": "Sunday"}[s_day]
        candidates.append(
            {
                "type": "slow_slot",
                "headline": f"{day_full} {s_start}-{s_end}:00 is {int(round(pct_below))}% below your average",
                "metric": {
                    "day": s_day,
                    "hour_start": s_start,
                    "hour_end": s_end,
                    "pct_below_avg": pct_below,
                    "est_net_gain_pkr": fc["expected"]["net_gain_pkr"],
                },
                "suggested_goal": "fill_slow_slot",
                "_impact": fc["expected"]["net_gain_pkr"],
            }
        )

    # 2. Win back lapsed regulars
    lapsed_members, _, _, _ = _find_audience_raw(merchant, "win_back", active_store)
    if lapsed_members:
        fc = _forecast_raw(merchant, len(lapsed_members), "win_back", "percent_off", 20, active_store)
        candidates.append(
            {
                "type": "win_back",
                "headline": f"{k_anon(len(lapsed_members))} regulars haven't visited in 30+ days",
                "metric": {
                    "lapsed_count": k_anon(len(lapsed_members)),
                    "est_net_gain_pkr": fc["expected"]["net_gain_pkr"],
                },
                "suggested_goal": "win_back",
                "_impact": fc["expected"]["net_gain_pkr"],
            }
        )

    # 3. Partner collab
    partners = _partner_match_raw(merchant, active_store)
    if partners and partners[0]["untapped_audience_raw"] >= 5:
        top_p = partners[0]
        fc = _forecast_raw(merchant, top_p["untapped_audience_raw"], "new_customers", "percent_off", 25, active_store)
        candidates.append(
            {
                "type": "partner",
                "headline": f"Partner with {top_p['name']} ({top_p['area']}) to reach {k_anon(top_p['untapped_audience_raw'])} untapped customers",
                "metric": {
                    "partner_id": top_p["partner_id"],
                    "partner_name": top_p["name"],
                    "shared_customers": k_anon(top_p["shared_customers_raw"]),
                    "untapped_audience": k_anon(top_p["untapped_audience_raw"]),
                    "est_net_gain_pkr": fc["expected"]["net_gain_pkr"],
                },
                "suggested_goal": "partner",
                "_impact": fc["expected"]["net_gain_pkr"],
            }
        )

    # 4. New customers
    new_members, _, _, _ = _find_audience_raw(merchant, "new_customers", active_store)
    if new_members:
        fc = _forecast_raw(merchant, len(new_members), "new_customers", "percent_off", 20, active_store)
        candidates.append(
            {
                "type": "new_customers",
                "headline": f"{k_anon(len(new_members))} nearby members match your category but haven't visited",
                "metric": {
                    "audience_size": k_anon(len(new_members)),
                    "est_net_gain_pkr": fc["expected"]["net_gain_pkr"],
                },
                "suggested_goal": "new_customers",
                "_impact": fc["expected"]["net_gain_pkr"],
            }
        )

    # 5. Tier upsell
    upsell_members, _, _, _ = _find_audience_raw(merchant, "upsell", active_store)
    if upsell_members:
        fc = _forecast_raw(merchant, len(upsell_members), "upsell", "free_item", 1, active_store)
        candidates.append(
            {
                "type": "tier_upsell",
                "headline": f"{k_anon(len(upsell_members))} high-spending regulars ready for an upsell offer",
                "metric": {
                    "audience_size": k_anon(len(upsell_members)),
                    "est_net_gain_pkr": fc["expected"]["net_gain_pkr"],
                },
                "suggested_goal": "upsell",
                "_impact": fc["expected"]["net_gain_pkr"],
            }
        )

    candidates.sort(key=lambda c: c["_impact"], reverse=True)
    top3 = []
    for priority, item in enumerate(candidates[:3], start=1):
        clean = {k: v for k, v in item.items() if not k.startswith("_")}
        clean["priority"] = priority
        top3.append(clean)

    return {"merchant_id": merchant_id, "opportunities": top3}
