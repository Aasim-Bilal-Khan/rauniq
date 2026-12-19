"""Deterministic mock data generator for Rauniq.

Generates merchants, customers, offers, redemptions, and an empty campaigns file
under ``data/`` with ``random.seed(42)``. Preserves existing ``data/`` unless
invoked with ``--force``.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SEED = 42
DATA_DIR = Path(__file__).resolve().parent / "data"

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

CATEGORY_INTEREST = {
    "restaurant": "food",
    "cafe": "coffee",
    "salon": "beauty",
    "retail": "fashion",
    "fitness": "fitness",
}

ALL_INTERESTS = ["food", "coffee", "beauty", "fashion", "fitness", "family", "deals"]

BILL_RANGES: dict[str, tuple[int, int]] = {
    "restaurant": (2000, 9000),
    "cafe": (800, 3000),
    "salon": (2500, 15000),
    "retail": (3000, 20000),
    "fitness": (3000, 8000),
}

AREA_COORDS: dict[tuple[str, str], tuple[float, float]] = {
    ("Islamabad", "F-6"): (33.7294, 73.0760),
    ("Islamabad", "F-7"): (33.7215, 73.0561),
    ("Islamabad", "F-10"): (33.6938, 73.0126),
    ("Islamabad", "Blue Area"): (33.7077, 73.0501),
    ("Islamabad", "G-11"): (33.6684, 72.9963),
    ("Rawalpindi", "Bahria Town"): (33.5227, 73.0951),
    ("Rawalpindi", "Saddar"): (33.5973, 73.0479),
    ("Lahore", "DHA Phase 5"): (31.4622, 74.4090),
    ("Lahore", "Gulberg III"): (31.5090, 74.3490),
    ("Lahore", "Johar Town"): (31.4697, 74.2728),
    ("Lahore", "MM Alam Road"): (31.5117, 74.3519),
}

MERCHANT_SPECS: list[tuple[str, str, str, str, str, str]] = [
    # (id, name, category, city, area, open_hours)
    # 10 restaurants
    ("m01", "Savour Karahi House", "restaurant", "Islamabad", "F-7", "12:00-23:00"),
    ("m02", "Spice Bazaar", "restaurant", "Lahore", "Gulberg III", "12:00-23:00"),
    ("m03", "Salt & Pepper Grill", "restaurant", "Lahore", "DHA Phase 5", "12:00-23:00"),
    ("m04", "Des Pardes", "restaurant", "Islamabad", "F-6", "12:00-23:00"),
    ("m05", "Qabaili Dastarkhwan", "restaurant", "Lahore", "MM Alam Road", "12:00-23:00"),
    ("m06", "Peshawari Tikka Co", "restaurant", "Rawalpindi", "Saddar", "12:00-23:00"),
    ("m07", "Chilman Kitchen", "restaurant", "Islamabad", "F-10", "12:00-23:00"),
    ("m08", "Dawat Express", "restaurant", "Islamabad", "Blue Area", "12:00-22:00"),
    ("m09", "Tandoor Street", "restaurant", "Islamabad", "G-11", "12:00-23:00"),
    ("m10", "Butt Kadai", "restaurant", "Lahore", "Johar Town", "12:00-23:00"),
    # 6 cafes
    ("m11", "Chai Khana", "cafe", "Islamabad", "F-7", "09:00-23:00"),
    ("m12", "Loaf & Latte", "cafe", "Lahore", "Gulberg III", "09:00-22:00"),
    ("m13", "Espresso Room", "cafe", "Lahore", "DHA Phase 5", "09:00-22:00"),
    ("m14", "Kohsar Roasters", "cafe", "Islamabad", "F-6", "08:00-22:00"),
    ("m15", "Mocca Lounge", "cafe", "Lahore", "MM Alam Road", "10:00-23:00"),
    ("m16", "Brew & Bake", "cafe", "Rawalpindi", "Saddar", "09:00-22:00"),
    # 6 salons
    ("m17", "Glow Studio", "salon", "Islamabad", "F-7", "11:00-21:00"),
    ("m18", "Velvet Salon", "salon", "Lahore", "Gulberg III", "11:00-21:00"),
    ("m19", "Noor Aesthetics", "salon", "Lahore", "DHA Phase 5", "11:00-21:00"),
    ("m20", "Studio Mirage", "salon", "Islamabad", "F-6", "11:00-21:00"),
    ("m21", "Lush Hair Bar", "salon", "Lahore", "MM Alam Road", "11:00-21:00"),
    ("m22", "Glamour Parlour", "salon", "Rawalpindi", "Saddar", "11:00-20:00"),
    # 4 retail
    ("m23", "Khaadi Craft", "retail", "Islamabad", "F-7", "11:00-22:00"),
    ("m24", "Almirah Studio", "retail", "Islamabad", "Blue Area", "11:00-21:00"),
    ("m25", "Sana Apparel", "retail", "Lahore", "Gulberg III", "11:00-22:00"),
    ("m26", "Urban Thread", "retail", "Rawalpindi", "Bahria Town", "11:00-22:00"),
    # 4 fitness
    ("m27", "Iron Works Gym", "fitness", "Islamabad", "F-7", "07:00-22:00"),
    ("m28", "Core Fitness Studio", "fitness", "Rawalpindi", "Bahria Town", "07:00-22:00"),
    ("m29", "FitLab DHA", "fitness", "Lahore", "DHA Phase 5", "06:00-22:00"),
    ("m30", "Apex Athletics", "fitness", "Lahore", "Johar Town", "07:00-22:00"),
]

OFFER_TEMPLATES: dict[str, list[tuple[str, str, int]]] = {
    "restaurant": [
        ("Buy 1 Get 1 Zinger Burger", "bogo", 1),
        ("20% off Family Karahi Platter", "percent_off", 20),
        ("Free Mint Margarita with Main Course", "free_item", 1),
        ("30% off Weekday Lunch", "percent_off", 30),
        ("Buy 1 Get 1 Chicken Tikka Wrap", "bogo", 1),
        ("15% off Dinner Buffet", "percent_off", 15),
    ],
    "cafe": [
        ("Buy 1 Get 1 Iced Latte", "bogo", 1),
        ("20% off Breakfast Combo", "percent_off", 20),
        ("Free Croissant with Specialty Coffee", "free_item", 1),
        ("25% off Evening Chai & Snacks", "percent_off", 25),
        ("Buy 1 Get 1 Cappuccino", "bogo", 1),
    ],
    "salon": [
        ("30% off Hair Styling", "percent_off", 30),
        ("25% off Hydra Facial", "percent_off", 25),
        ("Free Blow Dry with Hair Color", "free_item", 1),
        ("Buy 1 Get 1 Manicure & Pedicure", "bogo", 1),
        ("20% off Grooming Package", "percent_off", 20),
    ],
    "retail": [
        ("25% off Unstitched Collection", "percent_off", 25),
        ("20% off Pret Wear", "percent_off", 20),
        ("Free Tote Bag on Purchase", "free_item", 1),
        ("Buy 1 Get 1 Basic Tee", "bogo", 1),
        ("15% off New Arrivals", "percent_off", 15),
    ],
    "fitness": [
        ("Buy 1 Get 1 Day Pass", "bogo", 1),
        ("30% off Monthly Membership", "percent_off", 30),
        ("Free Personal Training Session", "free_item", 1),
        ("20% off Group Fitness Classes", "percent_off", 20),
        ("Free Protein Shake after Workout", "free_item", 1),
    ],
}

FIRST_NAMES = [
    "Ali", "Ahmed", "Bilal", "Usman", "Hamza", "Omar", "Hassan", "Zain", "Saad", "Faisal",
    "Imran", "Kamran", "Tariq", "Salman", "Asad", "Danish", "Farhan", "Junaid", "Nadeem", "Raza",
    "Ayesha", "Fatima", "Zara", "Sana", "Hira", "Mariam", "Amna", "Nida", "Sadia", "Mehwish",
    "Kiran", "Iqra", "Areeba", "Maham", "Rabia", "Anam", "Nimra", "Hafsa", "Mina", "Bushra",
]

LAST_NAMES = [
    "Khan", "Ahmed", "Malik", "Butt", "Raza", "Sheikh", "Qureshi", "Siddiqui", "Hussain", "Chaudhry",
    "Mirza", "Rana", "Javed", "Iqbal", "Abbasi", "Khattak", "Afridi", "Gilani", "Baig", "Dar",
]

SLOW_LUNCH_MERCHANTS = {"m01", "m02", "m03", "m04", "m11", "m12"}

PARTNER_PAIRS: list[tuple[str, str, str]] = [
    # (merchant_a, merchant_b, interest required on untapped customers of A)
    ("m01", "m17", "beauty"),   # F-7 restaurant + salon
    ("m02", "m18", "beauty"),   # Gulberg III restaurant + salon
    ("m03", "m19", "beauty"),   # DHA Phase 5 restaurant + salon
    ("m11", "m27", "fitness"),  # F-7 cafe + fitness
]


def _parse_open_hours(open_hours: str) -> tuple[int, int]:
    """Return (start_hour, end_hour) from an 'HH:MM-HH:MM' string."""
    start_str, end_str = open_hours.split("-")
    return int(start_str.split(":")[0]), int(end_str.split(":")[0])


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle distance in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _generate_merchants(rng: random.Random) -> list[dict[str, Any]]:
    """Build 30 realistic Pakistani merchants with tight area coordinates."""
    merchants: list[dict[str, Any]] = []
    for idx, (mid, name, category, city, area, open_hours) in enumerate(MERCHANT_SPECS, start=1):
        base_lat, base_lng = AREA_COORDS[(city, area)]
        # Keep jitter within ~0.0055 deg (~600 m) so same-area merchants are <1.5 km apart.
        lat = round(base_lat + rng.uniform(-0.005, 0.005), 6)
        lng = round(base_lng + rng.uniform(-0.005, 0.005), 6)
        low, high = BILL_RANGES[category]
        avg_bill = int(round(rng.uniform(low * 1.15, high * 0.72) / 50.0) * 50)
        merchants.append(
            {
                "id": mid,
                "name": name,
                "category": category,
                "city": city,
                "area": area,
                "lat": lat,
                "lng": lng,
                "avg_bill_pkr": avg_bill,
                "open_hours": open_hours,
            }
        )
    return merchants


def _generate_customers(rng: random.Random, today: date) -> list[dict[str, Any]]:
    """Build 400 customers with realistic Pakistani names (internal only)."""
    all_names = [f"{fn} {ln}" for fn in FIRST_NAMES for ln in LAST_NAMES]
    rng.shuffle(all_names)
    selected_names = all_names[:400]

    city_areas: dict[str, list[str]] = defaultdict(list)
    for city, area in AREA_COORDS:
        city_areas[city].append(area)

    cities = ["Islamabad", "Lahore", "Rawalpindi"]
    city_weights = [0.39, 0.41, 0.20]

    # Exact tier distribution: classic 55% (220), gold 30% (120), platinum 15% (60).
    tiers = ["classic"] * 220 + ["gold"] * 120 + ["platinum"] * 60
    rng.shuffle(tiers)

    customers: list[dict[str, Any]] = []
    for i in range(400):
        cid = f"c{i + 1:03d}"
        city = rng.choices(cities, weights=city_weights, k=1)[0]
        area = rng.choice(city_areas[city])
        num_interests = rng.randint(2, 4)
        interests = rng.sample(ALL_INTERESTS, k=num_interests)
        joined_days_ago = rng.randint(120, 450)
        joined_date = (today - timedelta(days=joined_days_ago)).isoformat()
        customers.append(
            {
                "id": cid,
                "name": selected_names[i],
                "city": city,
                "area": area,
                "membership_tier": tiers[i],
                "interests": interests,
                "joined_date": joined_date,
            }
        )

    # Ensure enough customers in each city have "beauty" / "fitness" for partner seeding.
    isb_custs = [c for c in customers if c["city"] == "Islamabad"]
    lhr_custs = [c for c in customers if c["city"] == "Lahore"]
    for pool, interest, needed in [
        (isb_custs, "beauty", 65),
        (isb_custs, "fitness", 65),
        (lhr_custs, "beauty", 80),
    ]:
        have = sum(1 for c in pool if interest in c["interests"])
        for c in pool:
            if have >= needed:
                break
            if interest not in c["interests"]:
                c["interests"].append(interest)
                if len(c["interests"]) > 4:
                    c["interests"].pop(0)
                have += 1

    return customers


def _generate_offers(rng: random.Random, merchants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build exactly 80 offers (2-4 per merchant)."""
    offers: list[dict[str, Any]] = []
    # 20 merchants get 3 offers, 10 merchants get 2 offers -> 80 total.
    offer_counts = [3] * 20 + [2] * 10
    rng.shuffle(offer_counts)

    oid_counter = 1
    for merchant, count in zip(merchants, offer_counts):
        templates = rng.sample(OFFER_TEMPLATES[merchant["category"]], k=count)
        low_bill = BILL_RANGES[merchant["category"]][0]
        for title, otype, value in templates:
            tier = rng.choices(
                ["all", "classic", "gold", "platinum"],
                weights=[0.5, 0.2, 0.2, 0.1],
                k=1,
            )[0]
            valid_days = WEEKDAYS[:] if rng.random() < 0.65 else sorted(
                rng.sample(WEEKDAYS, k=rng.randint(3, 5)),
                key=lambda d: WEEKDAYS.index(d),
            )
            min_bill = int(round(rng.uniform(low_bill * 0.5, merchant["avg_bill_pkr"] * 0.8) / 100.0) * 100)
            offers.append(
                {
                    "id": f"o{oid_counter:03d}",
                    "merchant_id": merchant["id"],
                    "title": title,
                    "type": otype,
                    "value": value,
                    "membership_tier": tier,
                    "valid_days": valid_days,
                    "min_bill": max(500, min_bill),
                }
            )
            oid_counter += 1
    return offers


def _compute_amounts(
    rng: random.Random,
    merchant: dict[str, Any],
    offer: dict[str, Any],
    tier: str,
) -> tuple[int, int]:
    """Compute realistic (bill_amount, saved_amount) in PKR."""
    low, high = BILL_RANGES[merchant["category"]]
    # Center bills around the merchant's avg_bill while respecting category range.
    raw = rng.gauss(merchant["avg_bill_pkr"], (high - low) * 0.22)
    bill = max(low, min(high, raw))
    if tier == "platinum":
        bill *= rng.uniform(1.25, 1.35)
    elif tier == "gold":
        bill *= rng.uniform(1.05, 1.12)
    bill_amount = int(round(bill / 50.0) * 50)
    bill_amount = max(int(offer["min_bill"]), bill_amount)

    otype = offer["type"]
    if otype == "percent_off":
        saved = bill_amount * (offer["value"] / 100.0)
    elif otype == "bogo":
        saved = bill_amount * rng.uniform(0.32, 0.48)
    else:  # free_item
        saved = bill_amount * rng.uniform(0.14, 0.26)
    saved_amount = int(round(saved / 10.0) * 10)
    saved_amount = max(50, min(int(bill_amount * 0.55), saved_amount))
    return bill_amount, saved_amount


def _pick_datetime(
    rng: random.Random,
    merchant: dict[str, Any],
    today: date,
    min_days_ago: int = 0,
    max_days_ago: int = 119,
    force_lunch_non_tue_wed: bool = False,
) -> tuple[str, str]:
    """Choose a redemption (date_str, time_str) matching category peaks and slow slots."""
    open_h, close_h = _parse_open_hours(merchant["open_hours"])
    cat = merchant["category"]
    mid = merchant["id"]

    # Choose date respecting weekday weights.
    candidate_days = list(range(min_days_ago, max_days_ago + 1))
    day_weights = []
    for d in candidate_days:
        dt = today - timedelta(days=d)
        wd = dt.weekday()  # 0=Mon .. 6=Sun
        w = 1.0
        if cat == "restaurant":
            w = 1.75 if wd in (4, 5, 6) else 0.9
        elif cat == "salon":
            w = 1.85 if wd in (4, 5, 6) else 0.85
        elif cat == "cafe":
            w = 1.2 if wd in (4, 5, 6) else 1.0
        if force_lunch_non_tue_wed and wd in (1, 2):
            w = 0.0
        day_weights.append(w)

    days_ago = rng.choices(candidate_days, weights=day_weights, k=1)[0]
    chosen_date = today - timedelta(days=days_ago)
    wd = chosen_date.weekday()

    if force_lunch_non_tue_wed:
        hour = rng.randint(12, 14)
    else:
        hours = list(range(open_h, close_h))
        h_weights = []
        for h in hours:
            w = 1.0
            if cat == "restaurant":
                if 19 <= h <= 21:
                    w = 3.2
                elif 12 <= h <= 14:
                    w = 1.6
            elif cat == "salon":
                if wd in (4, 5, 6) and 13 <= h <= 17:
                    w = 3.0
                elif 13 <= h <= 17:
                    w = 1.7
            elif cat == "cafe":
                if 17 <= h <= 20:
                    w = 2.0
                elif 12 <= h <= 14:
                    w = 1.4
            elif cat == "fitness":
                if 7 <= h <= 9 or 17 <= h <= 20:
                    w = 2.4
            if mid in SLOW_LUNCH_MERCHANTS and wd in (1, 2) and 12 <= h <= 14:
                w *= 0.25
            h_weights.append(w)
        hour = rng.choices(hours, weights=h_weights, k=1)[0]

    minute = rng.randint(0, 59)
    return chosen_date.isoformat(), f"{hour:02d}:{minute:02d}"


def _generate_redemptions(
    rng: random.Random,
    merchants: list[dict[str, Any]],
    customers: list[dict[str, Any]],
    offers: list[dict[str, Any]],
    today: date,
) -> list[dict[str, Any]]:
    """Generate ~4,000 redemptions with all demo patterns seeded explicitly."""
    by_merchant_offers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for o in offers:
        by_merchant_offers[o["merchant_id"]].append(o)

    merchant_by_id = {m["id"]: m for m in merchants}
    customer_by_id = {c["id"]: c for c in customers}
    custs_by_city: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in customers:
        custs_by_city[c["city"]].append(c)

    redemptions: list[dict[str, Any]] = []
    rid_counter = 1

    # Constraints enforced across all later random rows so seeded patterns hold strictly.
    blocked_recent: set[tuple[str, str]] = set()  # (merchant_id, customer_id) cannot visit in last 30d
    blocked_never: set[tuple[str, str]] = set()   # (merchant_id, customer_id) can never visit

    def add_row(
        merchant_id: str,
        customer_id: str,
        min_days_ago: int = 0,
        max_days_ago: int = 119,
        force_lunch_non_tue_wed: bool = False,
        specific_date: date | None = None,
        specific_hour: int | None = None,
    ) -> None:
        nonlocal rid_counter
        merchant = merchant_by_id[merchant_id]
        customer = customer_by_id[customer_id]
        offer = rng.choice(by_merchant_offers[merchant_id])
        if specific_date is not None and specific_hour is not None:
            d_str = specific_date.isoformat()
            t_str = f"{specific_hour:02d}:{rng.randint(0, 59):02d}"
        else:
            d_str, t_str = _pick_datetime(
                rng,
                merchant,
                today,
                min_days_ago=min_days_ago,
                max_days_ago=max_days_ago,
                force_lunch_non_tue_wed=force_lunch_non_tue_wed,
            )
        bill_amount, saved_amount = _compute_amounts(rng, merchant, offer, customer["membership_tier"])
        redemptions.append(
            {
                "id": f"r{rid_counter:04d}",
                "customer_id": customer_id,
                "merchant_id": merchant_id,
                "offer_id": offer["id"],
                "date": d_str,
                "time": t_str,
                "bill_amount": bill_amount,
                "saved_amount": saved_amount,
            }
        )
        rid_counter += 1

    # Pattern (c): Partner overlaps & untapped interest-matched audiences.
    used_for_partner: dict[str, set[str]] = defaultdict(set)
    for m_a, m_b, target_interest in PARTNER_PAIRS:
        city = merchant_by_id[m_a]["city"]
        city_pool = [c for c in custs_by_city[city] if c["id"] not in used_for_partner[city]]
        interested = [c for c in city_pool if target_interest in c["interests"]]
        other = [c for c in city_pool if target_interest not in c["interests"]]
        rng.shuffle(interested)
        rng.shuffle(other)

        shared_custs = (interested[:20] + other[:10])[:28]
        untapped_custs = [c for c in interested if c not in shared_custs][:28]

        for c in shared_custs:
            used_for_partner[city].add(c["id"])
            add_row(m_a, c["id"], min_days_ago=1, max_days_ago=90)
            add_row(m_b, c["id"], min_days_ago=1, max_days_ago=90)

        for c in untapped_custs:
            used_for_partner[city].add(c["id"])
            blocked_never.add((m_b, c["id"]))
            add_row(m_a, c["id"], min_days_ago=1, max_days_ago=60)

    # Pattern (b): Lapsed regulars (every merchant gets 16-24 customers with 3-4 visits 31-75 days ago).
    for m in merchants:
        mid = m["id"]
        city_pool = [
            c for c in custs_by_city[m["city"]]
            if (mid, c["id"]) not in blocked_never and c["id"] not in used_for_partner[m["city"]]
        ]
        # Fallback if city pool without partner customers is small (only Rawalpindi/Lahore unaffected).
        if len(city_pool) < 25:
            city_pool = [c for c in custs_by_city[m["city"]] if (mid, c["id"]) not in blocked_never]
        lapsed_count = rng.randint(16, 20)
        chosen_lapsed = rng.sample(city_pool, k=min(lapsed_count, len(city_pool)))
        for c in chosen_lapsed:
            blocked_recent.add((mid, c["id"]))
            visits = rng.randint(3, 4)
            for _ in range(visits):
                add_row(mid, c["id"], min_days_ago=31, max_days_ago=75)

    # Remove any accidental visits in last 30 days for blocked_recent pairs from partner seeding.
    cutoff_30 = (today - timedelta(days=30)).isoformat()
    redemptions[:] = [
        r for r in redemptions
        if not ((r["merchant_id"], r["customer_id"]) in blocked_recent and r["date"] >= cutoff_30)
    ]

    # Pattern (a): Strengthen non-Tue/Wed lunch hours for slow-slot merchants so gap is reliably >55%.
    for mid in SLOW_LUNCH_MERCHANTS:
        m = merchant_by_id[mid]
        pool = [c for c in custs_by_city[m["city"]] if (mid, c["id"]) not in blocked_never]
        for _ in range(36):
            c = rng.choice(pool)
            min_d = 31 if (mid, c["id"]) in blocked_recent else 0
            add_row(mid, c["id"], min_days_ago=min_d, max_days_ago=119, force_lunch_non_tue_wed=True)

    # Fill remaining redemptions up to ~4,050 using weighted customer & merchant selection.
    target_total = 4050
    merchant_weights = [
        1.45 if m["category"] == "restaurant" else 1.15 if m["category"] == "cafe" else 1.0
        for m in merchants
    ]

    while len(redemptions) < target_total:
        m = rng.choices(merchants, weights=merchant_weights, k=1)[0]
        mid = m["id"]
        cat_interest = CATEGORY_INTEREST[m["category"]]

        # Mostly same-city customers (92%), occasionally visitors (8%).
        pool = custs_by_city[m["city"]] if rng.random() < 0.92 else customers
        eligible = [c for c in pool if (mid, c["id"]) not in blocked_never]
        if not eligible:
            continue

        c_weights = []
        for c in eligible:
            w = 1.0
            if cat_interest in c["interests"]:
                w *= 2.4
            if c["area"] == m["area"]:
                w *= 1.5
            # Pattern (e): platinum redeems more often, gold slightly more.
            if c["membership_tier"] == "platinum":
                w *= 1.85
            elif c["membership_tier"] == "gold":
                w *= 1.25
            c_weights.append(w)

        c = rng.choices(eligible, weights=c_weights, k=1)[0]
        min_d = 31 if (mid, c["id"]) in blocked_recent else 0
        add_row(mid, c["id"], min_days_ago=min_d, max_days_ago=119)

    redemptions.sort(key=lambda r: (r["date"], r["time"], r["id"]))
    for idx, r in enumerate(redemptions, start=1):
        r["id"] = f"r{idx:04d}"
    return redemptions


def _verify_and_summarize(
    merchants: list[dict[str, Any]],
    customers: list[dict[str, Any]],
    offers: list[dict[str, Any]],
    redemptions: list[dict[str, Any]],
    today: date,
) -> None:
    """Print dataset counts and verify all seeded patterns."""
    cutoff_30 = (today - timedelta(days=30)).isoformat()
    cust_by_id = {c["id"]: c for c in customers}
    merch_by_id = {m["id"]: m for m in merchants}

    print(f"Generated data in {DATA_DIR} (today={today.isoformat()}, seed={SEED}):")
    print(f"  merchants:   {len(merchants)}")
    print(f"  customers:   {len(customers)}")
    print(f"  offers:      {len(offers)}")
    print(f"  redemptions: {len(redemptions)}")

    # (a) Slow lunch check
    slow_found = []
    for m in merchants:
        if m["category"] not in ("restaurant", "cafe"):
            continue
        tue_wed = 0
        other_days = 0
        for r in redemptions:
            if r["merchant_id"] != m["id"]:
                continue
            h = int(r["time"].split(":")[0])
            if not (12 <= h < 15):
                continue
            wd = date.fromisoformat(r["date"]).weekday()
            if wd in (1, 2):
                tue_wed += 1
            else:
                other_days += 1
        avg_tw = tue_wed / 2.0
        avg_other = other_days / 5.0
        if avg_other > 0 and avg_tw <= avg_other * 0.5:
            drop_pct = round((1 - avg_tw / avg_other) * 100, 1)
            slow_found.append(f"{m['id']} {m['name']} (-{drop_pct}%)")
    print(f"  [a] Slow Tue+Wed lunch merchants (>=50% below avg): {len(slow_found)}")
    for item in slow_found:
        print(f"      - {item}")

    # (b) Lapsed regulars check
    lapsed_counts = []
    for m in merchants:
        visits: dict[str, list[str]] = defaultdict(list)
        for r in redemptions:
            if r["merchant_id"] == m["id"]:
                visits[r["customer_id"]].append(r["date"])
        lapsed = sum(1 for ds in visits.values() if len(ds) >= 3 and max(ds) < cutoff_30)
        lapsed_counts.append(lapsed)
    print(f"  [b] Lapsed regulars per merchant: min={min(lapsed_counts)}, max={max(lapsed_counts)}")

    # (c) Partner overlap check
    print("  [c] Partner overlaps:")
    for m_a, m_b, interest in PARTNER_PAIRS:
        vis_a = {r["customer_id"] for r in redemptions if r["merchant_id"] == m_a}
        vis_b = {r["customer_id"] for r in redemptions if r["merchant_id"] == m_b}
        shared = len(vis_a & vis_b)
        untapped = sum(1 for cid in (vis_a - vis_b) if interest in cust_by_id[cid]["interests"])
        dist = _haversine_km(
            merch_by_id[m_a]["lat"],
            merch_by_id[m_a]["lng"],
            merch_by_id[m_b]["lat"],
            merch_by_id[m_b]["lng"],
        )
        print(
            f"      - {m_a} ({merch_by_id[m_a]['name']}) + {m_b} ({merch_by_id[m_b]['name']}): "
            f"shared={shared}, untapped_{interest}={untapped}, dist={dist:.2f}km"
        )

    # (d) Restaurant weekend + evening share
    rest_ids = {m["id"] for m in merchants if m["category"] == "restaurant"}
    rest_rows = [r for r in redemptions if r["merchant_id"] in rest_ids]
    wknd_share = sum(1 for r in rest_rows if date.fromisoformat(r["date"]).weekday() in (4, 5, 6)) / len(rest_rows)
    eve_share = sum(1 for r in rest_rows if 19 <= int(r["time"].split(":")[0]) < 22) / len(rest_rows)
    print(f"  [d] Restaurants Fri-Sun share: {wknd_share:.1%}, 19:00-22:00 share: {eve_share:.1%}")

    # (e) Platinum stats
    tier_rows: dict[str, list[int]] = defaultdict(list)
    tier_cust_counts: dict[str, int] = defaultdict(int)
    for c in customers:
        tier_cust_counts[c["membership_tier"]] += 1
    for r in redemptions:
        tier = cust_by_id[r["customer_id"]]["membership_tier"]
        tier_rows[tier].append(r["bill_amount"])
    parts = []
    for t in ("classic", "gold", "platinum"):
        avg_b = sum(tier_rows[t]) / len(tier_rows[t])
        freq = len(tier_rows[t]) / tier_cust_counts[t]
        parts.append(f"{t}: {freq:.1f} visits/cust, avg PKR {avg_b:,.0f}")
    print("  [e] Tier lift: " + " | ".join(parts))


def generate_all(force: bool = False) -> None:
    """Write all JSON mock data files to ``DATA_DIR``."""
    expected_files = ["merchants.json", "customers.json", "offers.json", "redemptions.json", "campaigns.json"]
    if DATA_DIR.exists() and not force and all((DATA_DIR / f).exists() for f in expected_files):
        print(f"{DATA_DIR} already exists. Use --force to regenerate.")
        return

    rng = random.Random(SEED)
    today = date.today()
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    merchants = _generate_merchants(rng)
    customers = _generate_customers(rng, today)
    offers = _generate_offers(rng, merchants)
    redemptions = _generate_redemptions(rng, merchants, customers, offers, today)

    payloads: dict[str, Any] = {
        "merchants.json": merchants,
        "customers.json": customers,
        "offers.json": offers,
        "redemptions.json": redemptions,
        "campaigns.json": [],
    }
    for filename, content in payloads.items():
        (DATA_DIR / filename).write_text(json.dumps(content, indent=2), encoding="utf-8")

    _verify_and_summarize(merchants, customers, offers, redemptions, today)


def main() -> None:
    """CLI entrypoint for mock data generation."""
    parser = argparse.ArgumentParser(description="Generate mock data for Rauniq.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing data/ files.")
    args = parser.parse_args()
    generate_all(force=args.force)


if __name__ == "__main__":
    main()
