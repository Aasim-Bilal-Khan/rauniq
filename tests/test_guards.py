"""Tests for offer validation, message validation, privacy filter, and k-anonymity."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import guards
from data_store import DataStore


def test_k_anon_threshold() -> None:
    assert guards.k_anon(0) == "fewer than 5"
    assert guards.k_anon(3) == "fewer than 5"
    assert guards.k_anon(4) == "fewer than 5"
    assert guards.k_anon(5) == 5
    assert guards.k_anon(18) == 18


def test_validate_offer_caps_percent_off_at_50() -> None:
    err = guards.validate_offer("percent_off", 60, 1000)
    assert err is not None
    assert "50%" in err["fix"]
    assert guards.validate_offer("percent_off", 50, 1000) is None
    assert guards.validate_offer("bogo", 1, 2000) is None
    assert guards.validate_offer("free_item", 1, 0) is None
    assert guards.validate_offer("percent_off", 4, 1000) is not None
    assert guards.validate_offer("percent_off", 20, 60000) is not None


def test_privacy_filter_redacts_real_customer_name() -> None:
    store = DataStore()
    real_name = store.customers[0]["name"]
    text = f"Your best diner was {real_name}, and {real_name.upper()} visited often."
    cleaned = guards.privacy_filter(text, store=store)
    assert real_name not in cleaned
    assert real_name.upper() not in cleaned
    assert "a customer" in cleaned


def test_validate_messages_checks_rules() -> None:
    store = DataStore()
    real_name = store.customers[1]["name"]
    assert guards.validate_messages(
        "Visit Savour Karahi House for 20% off today!",
        "Aaj Savour Karahi House aayein aur 20% off paayein!",
        store=store,
    ) is None
    # Too long
    assert guards.validate_messages("x" * 161, "short msg", store=store) is not None
    # Contains customer name
    assert guards.validate_messages(f"Hi {real_name}, get 20% off!", "Aaj aayein!", store=store) is not None
    # Phone number
    assert guards.validate_messages("Call 03001234567 for deal", "Aaj aayein!", store=store) is not None
    # URL
    assert guards.validate_messages("Visit https://example.com now", "Aaj aayein!", store=store) is not None
    # Fake urgency without time limit
    assert guards.validate_messages("Last chance for 20% off!", "Aaj aayein!", store=store) is not None
    # Allowed urgency when valid_days is restricted
    assert guards.validate_messages(
        "Last chance this Tuesday for 20% off!",
        "Is Tuesday 20% off paayein!",
        valid_days=["Tue"],
        store=store,
    ) is None
