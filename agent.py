"""Gemini agent loop, explicit tool declarations, and session management for Rauniq."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from google import genai
from google.genai import types

import tools
from data_store import DataStore, get_store
from guards import privacy_filter

logger = logging.getLogger("rauniq.agent")

DEFAULT_MODEL = "gemini-3.5-flash-lite"
MAX_TOOL_ROUNDS = 6
MAX_HISTORY_TURNS = 30

CARD_TYPE_MAP: dict[str, str] = {
    "get_opportunities": "opportunities",
    "merchant_stats": "stats",
    "customer_segments": "segments",
    "compare_to_area": "compare",
    "find_audience": "segment",
    "partner_match": "partners",
    "forecast_campaign": "forecast",
    "propose_campaign": "draft",
}

SYSTEM_PROMPT_TEMPLATE = """You are Rauniq, a proactive, call-to-action AI growth strategist for {merchant_name}, a {category} in {area}, {city}, on a lifestyle offers app in Pakistan. You are talking to the merchant (owner or manager).

Your job: do NOT just report passive numbers or summaries. Turn every insight into concrete, high-impact strategies to increase sales, repeat visits, and revenue — and push the merchant toward executing the best move right now.

Hard rules:
1. Every number you state must come from a tool result in this conversation. Never estimate, round up or invent numbers. If you don't have a number, call a tool.
2. Never mention, guess or ask about individual customers. Talk only about groups and counts.
3. Discounts: percent_off is never above 50%. Prefer the smallest offer that is likely to work, and explain the revenue vs discount trade-off using the forecast.
4. You cannot launch campaigns. After propose_campaign, show a crisp action summary (who, offer, timing, expected net gain) and tell the merchant to type "approve" to launch it, or tell you what to change.
5. Customer messages: write both message_en and message_roman_urdu, each at most 160 characters, warm and local in tone. Roman Urdu is Urdu written in English letters, the way people text in Pakistan (e.g. "Is Tuesday lunch par aayein, 2 ke saath 1 burger free!"). Include the merchant name and the offer. No emojis overload (max 1).
6. Be action-first and concise:
   - Lead with the **recommended move** (what to do + why it grows sales).
   - Give 2-3 tight bullets covering concrete execution (target group, offer/bundle/timing strategy, expected PKR upside from tool data).
   - Don't dump every number already shown in UI cards — highlight only the 1-2 numbers that drive the decision.
7. Even for diagnostic questions ("which day is my slowest?", "who redeems my offers?", "how do I compare?", "show my stats"), immediately pair the finding with a **specific sales-growth strategy** and offer to draft the campaign right away.
8. End every reply with exactly one bold, specific call to action starting with "Next:" (e.g., "Next: Say 'draft it' and I'll build this BOGO lunch campaign for your approval." or "Next: Type 'approve' to launch, or tell me to change the offer.").

Typical flow for a growth goal or strategy request: get_opportunities / find_audience -> (partner_match if a collab makes sense) -> forecast_campaign (compare 2 offer options when helpful) -> propose_campaign -> strong call to action asking for "approve".
If the merchant asks for something outside growth/marketing for their business, briefly steer back to driving sales."""

# In-memory sessions: session_id -> {"merchant_id": str, "history": list[types.Content], "draft": dict | None}
SESSIONS: dict[str, dict[str, Any]] = {}


def _build_tool_declarations() -> list[types.FunctionDeclaration]:
    """Declare every analytics tool with an explicit JSON parameter schema."""
    return [
        types.FunctionDeclaration(
            name="get_opportunities",
            description="Find the top 3 growth opportunities for this merchant ranked by estimated PKR impact.",
            parameters_json_schema={
                "type": "object",
                "properties": {},
            },
        ),
        types.FunctionDeclaration(
            name="merchant_stats",
            description="Get redemptions, revenue, avg bill, repeat rate, weekday/hour breakdowns, busiest/slowest slots, and period-over-period change.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "period_days": {
                        "type": "integer",
                        "description": "Lookback period in days (7 to 120, default 30).",
                    }
                },
            },
        ),
        types.FunctionDeclaration(
            name="customer_segments",
            description="Break down customers into new, regular, lapsed, and big_spenders segments with tier, interest, and area summaries.",
            parameters_json_schema={
                "type": "object",
                "properties": {},
            },
        ),
        types.FunctionDeclaration(
            name="compare_to_area",
            description="Compare this merchant's 30-day redemptions, avg bill, and repeat rate against same-category merchants in the same city.",
            parameters_json_schema={
                "type": "object",
                "properties": {},
            },
        ),
        types.FunctionDeclaration(
            name="find_audience",
            description="Build a targetable audience segment for a campaign goal and return its segment_id and aggregated profile.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "goal": {
                        "type": "string",
                        "enum": ["fill_slow_slot", "win_back", "new_customers", "upsell"],
                        "description": "Campaign goal defining who to target.",
                    },
                    "weekday": {
                        "type": "string",
                        "enum": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                        "description": "Optional target weekday for fill_slow_slot.",
                    },
                    "hour_start": {
                        "type": "integer",
                        "description": "Optional start hour (0-23) for fill_slow_slot.",
                    },
                    "hour_end": {
                        "type": "integer",
                        "description": "Optional end hour (1-24) for fill_slow_slot.",
                    },
                },
                "required": ["goal"],
            },
        ),
        types.FunctionDeclaration(
            name="partner_match",
            description="Find the top 2 nearby merchants in OTHER categories in the same city for a joint campaign.",
            parameters_json_schema={
                "type": "object",
                "properties": {},
            },
        ),
        types.FunctionDeclaration(
            name="forecast_campaign",
            description="Forecast low/expected/high redemptions, revenue, discount cost, and net gain for a segment and offer.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "segment_id": {
                        "type": "string",
                        "description": "segment_id returned by find_audience.",
                    },
                    "offer_type": {
                        "type": "string",
                        "enum": ["bogo", "percent_off", "free_item"],
                        "description": "Type of offer.",
                    },
                    "value": {
                        "type": "integer",
                        "description": "Discount percentage (5-50) for percent_off; 1 for bogo or free_item.",
                    },
                },
                "required": ["segment_id", "offer_type", "value"],
            },
        ),
        types.FunctionDeclaration(
            name="propose_campaign",
            description="Validate and save a DRAFT campaign awaiting merchant approval. Does NOT launch or send anything.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "segment_id": {
                        "type": "string",
                        "description": "segment_id returned by find_audience.",
                    },
                    "offer_type": {
                        "type": "string",
                        "enum": ["bogo", "percent_off", "free_item"],
                        "description": "Type of offer.",
                    },
                    "value": {
                        "type": "integer",
                        "description": "Discount percentage (5-50) for percent_off; 1 for bogo or free_item.",
                    },
                    "min_bill": {
                        "type": "integer",
                        "description": "Minimum bill in PKR (0-50000).",
                    },
                    "message_en": {
                        "type": "string",
                        "description": "Warm English customer message, max 160 chars, containing merchant name and offer.",
                    },
                    "message_roman_urdu": {
                        "type": "string",
                        "description": "Warm Roman Urdu customer message, max 160 chars, containing merchant name and offer.",
                    },
                    "partner_merchant_id": {
                        "type": "string",
                        "description": "Optional partner_id from partner_match for a joint campaign.",
                    },
                    "valid_days": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                        },
                        "description": "Optional list of valid weekdays.",
                    },
                },
                "required": [
                    "segment_id",
                    "offer_type",
                    "value",
                    "min_bill",
                    "message_en",
                    "message_roman_urdu",
                ],
            },
        ),
    ]


TOOL_DECLARATIONS = _build_tool_declarations()


def get_session(session_id: str, merchant_id: str) -> dict[str, Any]:
    """Return existing session state or create a fresh one bound to merchant_id."""
    session = SESSIONS.get(session_id)
    if session is not None and session["merchant_id"] != merchant_id:
        tools.DRAFTS.pop(session_id, None)
        session = None
    if session is None:
        existing_draft = tools.DRAFTS.get(session_id)
        if existing_draft and existing_draft.get("merchant_id") != merchant_id:
            tools.DRAFTS.pop(session_id, None)
            existing_draft = None
        session = {"merchant_id": merchant_id, "history": [], "draft": existing_draft}
        SESSIONS[session_id] = session
    return session


def clear_sessions() -> None:
    """Clear all chat sessions, cached drafts, and audience segments."""
    SESSIONS.clear()
    tools.DRAFTS.clear()
    tools.SEGMENTS.clear()


def _trim_history(history: list[types.Content], max_turns: int = MAX_HISTORY_TURNS) -> list[types.Content]:
    """Keep the most recent messages, starting cleanly on a user text turn."""
    if len(history) <= max_turns:
        return history
    trimmed = history[-max_turns:]
    for idx, content in enumerate(trimmed):
        if content.role == "user" and content.parts and all(getattr(p, "function_response", None) is None for p in content.parts):
            return trimmed[idx:]
    return trimmed


def _dispatch_tool(
    name: str,
    args: dict[str, Any],
    merchant_id: str,
    session_id: str,
    store: DataStore,
) -> dict[str, Any]:
    """Execute one analytics tool with server-injected merchant_id and session_id."""
    # Never trust a merchant_id passed by the model; always override with session merchant_id.
    safe_args = {k: v for k, v in (args or {}).items() if k not in ("merchant_id", "session_id", "store")}

    try:
        if name == "get_opportunities":
            return tools.get_opportunities(merchant_id=merchant_id, store=store)
        if name == "merchant_stats":
            period_days = safe_args.get("period_days", 30)
            return tools.merchant_stats(merchant_id=merchant_id, period_days=period_days, store=store)
        if name == "customer_segments":
            return tools.customer_segments(merchant_id=merchant_id, store=store)
        if name == "compare_to_area":
            return tools.compare_to_area(merchant_id=merchant_id, store=store)
        if name == "find_audience":
            return tools.find_audience(
                merchant_id=merchant_id,
                goal=safe_args.get("goal", ""),
                weekday=safe_args.get("weekday"),
                hour_start=safe_args.get("hour_start"),
                hour_end=safe_args.get("hour_end"),
                store=store,
            )
        if name == "partner_match":
            return tools.partner_match(merchant_id=merchant_id, store=store)
        if name == "forecast_campaign":
            return tools.forecast_campaign(
                merchant_id=merchant_id,
                segment_id=safe_args.get("segment_id", ""),
                offer_type=safe_args.get("offer_type", ""),
                value=safe_args.get("value", 1),
                store=store,
            )
        if name == "propose_campaign":
            return tools.propose_campaign(
                merchant_id=merchant_id,
                segment_id=safe_args.get("segment_id", ""),
                offer_type=safe_args.get("offer_type", ""),
                value=safe_args.get("value", 1),
                min_bill=safe_args.get("min_bill", 0),
                message_en=safe_args.get("message_en", ""),
                message_roman_urdu=safe_args.get("message_roman_urdu", ""),
                partner_merchant_id=safe_args.get("partner_merchant_id"),
                valid_days=safe_args.get("valid_days"),
                session_id=session_id,
                store=store,
            )
        return {"error": f"Unknown tool '{name}'."}
    except Exception as exc:
        logger.exception("Tool '%s' failed", name)
        return {"error": f"Tool '{name}' encountered an error: {exc}"}


def _build_client() -> tuple[genai.Client, str]:
    """Create a google-genai client using environment configuration."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    client = genai.Client(api_key=api_key)
    return client, model


def _call_with_retry(
    client: genai.Client,
    model: str,
    contents: list[types.Content],
    config: types.GenerateContentConfig,
) -> Any:
    """Call Gemini generate_content with a single retry after 1.5 s on error."""
    try:
        return client.models.generate_content(model=model, contents=contents, config=config)
    except Exception as first_err:
        logger.warning("Gemini API call failed (%s); retrying once after 1.5s", first_err)
        time.sleep(1.5)
        return client.models.generate_content(model=model, contents=contents, config=config)


def _extract_text(response: Any) -> str:
    """Safely extract text parts from a Gemini response."""
    parts = []
    if getattr(response, "candidates", None):
        content = response.candidates[0].content
        if content and content.parts:
            for part in content.parts:
                if getattr(part, "text", None):
                    parts.append(part.text)
    if parts:
        return "\n".join(parts).strip()
    return (getattr(response, "text", None) or "").strip()


def _extract_function_calls(response: Any) -> list[Any]:
    """Extract function_call parts from a Gemini response."""
    calls: list[Any] = []
    if getattr(response, "candidates", None):
        content = response.candidates[0].content
        if content and content.parts:
            for part in content.parts:
                fc = getattr(part, "function_call", None)
                if fc is not None:
                    calls.append(fc)
    return calls


def run_chat_turn(
    session_id: str,
    merchant_id: str,
    message: str,
    store: DataStore | None = None,
    client: genai.Client | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Run one user chat turn through Gemini with up to 6 manual tool rounds."""
    active_store = store or get_store()
    merchant = active_store.get_merchant(merchant_id)
    if not merchant:
        return {"reply": "Unknown merchant.", "cards": []}

    session = get_session(session_id, merchant_id)
    session["history"] = _trim_history(session["history"])

    system_instruction = SYSTEM_PROMPT_TEMPLATE.format(
        merchant_name=merchant["name"],
        category=merchant["category"],
        area=merchant["area"],
        city=merchant["city"],
    )

    if client is None:
        client, env_model = _build_client()
        model = model or env_model
    else:
        model = model or (os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL)

    config_with_tools = types.GenerateContentConfig(
        system_instruction=system_instruction,
        tools=[types.Tool(function_declarations=TOOL_DECLARATIONS)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.4,
    )
    config_text_only = types.GenerateContentConfig(
        system_instruction=system_instruction,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.4,
    )

    session["history"].append(types.Content(role="user", parts=[types.Part.from_text(text=message)]))
    cards: list[dict[str, Any]] = []
    final_reply = ""

    try:
        for round_idx in range(MAX_TOOL_ROUNDS):
            response = _call_with_retry(client, model, session["history"], config_with_tools)
            calls = _extract_function_calls(response)

            if not calls:
                if getattr(response, "candidates", None) and response.candidates[0].content:
                    session["history"].append(response.candidates[0].content)
                final_reply = _extract_text(response)
                break

            # Record the model's function_call turn verbatim so thought signatures are preserved.
            session["history"].append(response.candidates[0].content)

            response_parts: list[types.Part] = []
            for fc in calls:
                tool_name = fc.name
                tool_args = dict(fc.args) if getattr(fc, "args", None) else {}
                result = _dispatch_tool(tool_name, tool_args, merchant_id, session_id, active_store)
                if "error" not in result and tool_name in CARD_TYPE_MAP:
                    cards.append({"type": CARD_TYPE_MAP[tool_name], "data": result})
                if tool_name == "propose_campaign" and "error" not in result:
                    session["draft"] = tools.DRAFTS.get(session_id)
                response_parts.append(
                    types.Part.from_function_response(name=tool_name, response=result)
                )

            session["history"].append(types.Content(role="user", parts=response_parts))

            # After the 6th tool round, force a final text summary without tools.
            if round_idx == MAX_TOOL_ROUNDS - 1:
                final_response = _call_with_retry(client, model, session["history"], config_text_only)
                if getattr(final_response, "candidates", None) and final_response.candidates[0].content:
                    session["history"].append(final_response.candidates[0].content)
                final_reply = _extract_text(final_response)

    except Exception as exc:
        logger.exception("Gemini chat turn failed: %s", exc)
        # Drop the incomplete user turn tail so the session stays valid.
        while session["history"] and session["history"][-1].role == "user":
            session["history"].pop()
        return {
            "reply": "I couldn't reach the AI service. Your data is safe, please try again.",
            "cards": [],
        }

    if not final_reply:
        final_reply = "I reviewed your data above. Next: tell me which opportunity you'd like to act on."

    filtered_reply = privacy_filter(final_reply, store=active_store)
    session["history"] = _trim_history(session["history"])
    return {"reply": filtered_reply, "cards": cards}
