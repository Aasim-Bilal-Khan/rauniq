"""Safety guards for offers, messages, privacy filtering, and k-anonymity."""

from __future__ import annotations

import logging
import re
from typing import Any

from data_store import DataStore, get_store

logger = logging.getLogger("rauniq.guards")

ALLOWED_OFFER_TYPES = {"bogo", "percent_off", "free_item"}
WEEKDAYS = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}

PHONE_PATTERN = re.compile(r"(?:\+?92[\s\-]?|0)3\d{2}[\s\-]?\d{7}|\b\d{3}[\s\-]?\d{3}[\s\-]?\d{4}\b")
URL_PATTERN = re.compile(r"(?:https?://|www\.)\S+|\b[a-zA-Z0-9\-]+\.(?:com|pk|net|org|io|co)\b", re.IGNORECASE)
URGENCY_PHRASES = (
    "last chance",
    "act now",
    "hurry",
    "don't miss out",
    "dont miss out",
    "final hours",
    "expires soon",
    "limited time only",
    "only a few left",
    "running out fast",
)


def k_anon(n: int) -> int | str:
    """Apply k-anonymity threshold (k=5) to a count."""
    return "fewer than 5" if n < 5 else int(n)


def validate_offer(offer_type: str, value: Any, min_bill: Any) -> dict[str, str] | None:
    """Validate offer parameters. Returns None if valid, else {error, fix}."""
    if offer_type not in ALLOWED_OFFER_TYPES:
        return {
            "error": f"Invalid offer type '{offer_type}'.",
            "fix": "Use one of: bogo, percent_off, free_item.",
        }

    try:
        min_bill_num = float(min_bill)
    except (TypeError, ValueError):
        return {
            "error": "min_bill must be a number in PKR.",
            "fix": "Provide a min_bill between 0 and 50000 PKR.",
        }
    if min_bill_num < 0 or min_bill_num > 50000:
        return {
            "error": f"min_bill {min_bill_num:.0f} is out of allowed range (0-50,000 PKR).",
            "fix": "Set min_bill between 0 and 50000 PKR.",
        }

    if offer_type == "percent_off":
        if isinstance(value, bool) or not isinstance(value, int):
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            else:
                return {
                    "error": "percent_off value must be a whole integer.",
                    "fix": "Use an integer between 5 and 50.",
                }
        if value > 50:
            return {
                "error": f"percent_off value {value}% exceeds the cap.",
                "fix": "maximum allowed is 50%",
            }
        if value < 5:
            return {
                "error": f"percent_off value {value}% is below the minimum (5%).",
                "fix": "Use an integer between 5 and 50.",
            }
    return None


def _build_name_regex(store: DataStore | None = None) -> re.Pattern[str]:
    """Compile a case-insensitive regex matching any customer full name."""
    active_store = store or get_store()
    names = sorted({c["name"].strip() for c in active_store.customers if c.get("name")}, key=len, reverse=True)
    if not names:
        return re.compile(r"(?!)")
    joined = "|".join(re.escape(name) for name in names)
    return re.compile(rf"\b(?:{joined})\b", re.IGNORECASE)


def _contains_customer_name(text: str, store: DataStore | None = None) -> bool:
    """Return True if text contains any customer full name from customers.json."""
    return bool(_build_name_regex(store).search(text))


def validate_messages(
    message_en: str,
    message_roman_urdu: str,
    valid_days: list[str] | None = None,
    store: DataStore | None = None,
) -> dict[str, str] | None:
    """Validate English and Roman Urdu customer messages. Returns None if valid."""
    is_time_limited = bool(valid_days) and len(set(valid_days) & WEEKDAYS) < 7

    for label, text in (("message_en", message_en), ("message_roman_urdu", message_roman_urdu)):
        if not isinstance(text, str) or not text.strip():
            return {
                "error": f"{label} cannot be empty.",
                "fix": f"Write a short customer message for {label} (max 160 characters).",
            }
        cleaned = text.strip()
        if len(cleaned) > 160:
            return {
                "error": f"{label} is {len(cleaned)} characters (max 160).",
                "fix": f"Shorten {label} to 160 characters or fewer.",
            }
        if _contains_customer_name(cleaned, store=store):
            return {
                "error": f"{label} must not contain individual customer names.",
                "fix": "Remove customer names and address the audience generally.",
            }
        if PHONE_PATTERN.search(cleaned):
            return {
                "error": f"{label} must not contain phone numbers.",
                "fix": "Remove the phone number; customers redeem directly in the app.",
            }
        if URL_PATTERN.search(cleaned):
            return {
                "error": f"{label} must not contain URLs or links.",
                "fix": "Remove any URLs; direct customers to the Rauniq app instead.",
            }
        lowered = cleaned.lower()
        if not is_time_limited:
            for phrase in URGENCY_PHRASES:
                if phrase in lowered:
                    return {
                        "error": f"{label} uses urgency language ('{phrase}') without a time-limited offer.",
                        "fix": "Remove fake urgency phrasing, or specify restricted valid_days.",
                    }
    return None


def privacy_filter(text: str, store: DataStore | None = None) -> str:
    """Replace any customer full name found in text with 'a customer'."""
    if not text:
        return text
    pattern = _build_name_regex(store)
    matches = pattern.findall(text)
    if matches:
        logger.warning("privacy_filter redacted %d customer name occurrence(s): %s", len(matches), matches)
        return pattern.sub("a customer", text)
    return text
