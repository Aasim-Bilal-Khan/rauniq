"""FastAPI server, approval workflow, partner responses, and launch simulation for Rauniq."""

from __future__ import annotations

import logging
import os
import random
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import agent
import tools
from data_store import DataStore, get_store
from guards import k_anon, privacy_filter

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("rauniq.main")


def check_gemini_api_key() -> None:
    """Fail fast at startup with clear instructions if GEMINI_API_KEY is missing."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key_here":
        msg = (
            "\nERROR: GEMINI_API_KEY is not configured.\n"
            "How to fix:\n"
            "  1. Copy .env.example to .env\n"
            "  2. Set GEMINI_API_KEY to a valid key from https://aistudio.google.com/apikey\n"
            "  3. Restart the server.\n"
        )
        print(msg, file=sys.stderr)
        raise RuntimeError("Missing GEMINI_API_KEY. Copy .env.example to .env and add your key.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Validate required environment configuration on startup."""
    check_gemini_api_key()
    yield


app = FastAPI(title="Rauniq", description="AI growth agent for merchants", lifespan=lifespan)


class ChatRequest(BaseModel):
    """Payload for POST /api/chat."""

    session_id: str = Field(..., min_length=1, max_length=128)
    merchant_id: str = Field(..., min_length=1, max_length=32)
    message: str = Field(..., min_length=1, max_length=2000)


class PartnerResponseRequest(BaseModel):
    """Payload for POST /api/campaigns/{id}/partner-response."""

    merchant_id: str = Field(..., min_length=1, max_length=32)
    accept: bool


def _public_campaign(campaign: dict[str, Any], store: DataStore) -> dict[str, Any]:
    """Return a client-safe campaign dict without internal underscore keys."""
    clean = {k: v for k, v in campaign.items() if not k.startswith("_")}
    owner = store.get_merchant(clean["merchant_id"])
    clean["merchant_name"] = owner["name"] if owner else clean["merchant_id"]
    pid = clean.get("partner_merchant_id")
    if pid:
        partner = store.get_merchant(pid)
        clean["partner_name"] = partner["name"] if partner else pid
    else:
        clean["partner_name"] = None
    return clean


def _now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the single-page UI."""
    index_path = BASE_DIR / "static" / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI file static/index.html not found.")
    return FileResponse(index_path)


@app.get("/api/merchants")
def list_merchants() -> list[dict[str, Any]]:
    """Return basic merchant profiles for the selector dropdown."""
    store = get_store()
    return [
        {
            "id": m["id"],
            "name": m["name"],
            "category": m["category"],
            "area": m["area"],
            "city": m["city"],
        }
        for m in store.merchants
    ]


@app.get("/api/opportunities/{merchant_id}")
def get_merchant_opportunities(merchant_id: str) -> dict[str, Any]:
    """Return the top 3 growth opportunities for a merchant."""
    store = get_store()
    result = tools.get_opportunities(merchant_id, store=store)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.post("/api/chat")
def chat(req: ChatRequest) -> dict[str, Any]:
    """Handle merchant chat messages and enforce server-side approval."""
    store = get_store()
    merchant = store.get_merchant(req.merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail=f"Unknown merchant_id '{req.merchant_id}'.")

    # Server-enforced approval gate: runs BEFORE calling Gemini.
    if req.message.strip().lower() == "approve":
        session = agent.get_session(req.session_id, req.merchant_id)
        draft = tools.DRAFTS.get(req.session_id) or session.get("draft")
        if not draft or draft.get("merchant_id") != req.merchant_id:
            return {
                "reply": "There's no campaign waiting for approval yet. Tell me a goal and I'll draft one.",
                "cards": [],
            }

        now = _now_iso()
        status = "pending_partner" if draft.get("partner_merchant_id") else "approved"
        campaign = {
            **draft,
            "id": f"cmp_{uuid.uuid4().hex[:8]}",
            "status": status,
            "created_at": now,
            "approved_at": now,
        }
        store.add_campaign(campaign)
        tools.DRAFTS.pop(req.session_id, None)
        session["draft"] = None

        pub = _public_campaign(campaign, store)
        if status == "pending_partner":
            reply = (
                f"Campaign approved on your side and sent to {pub['partner_name']} for confirmation. "
                "Switch to their account in the dropdown to accept or decline. "
                "Next: check the Campaigns sidebar or wait for their response."
            )
        else:
            reply = (
                "Campaign approved and saved! It's now live in your Campaigns sidebar. "
                "Next: click 'Simulate launch' to see projected results."
            )
        return {
            "reply": privacy_filter(reply, store=store),
            "cards": [{"type": "campaign", "data": pub}],
        }

    return agent.run_chat_turn(
        session_id=req.session_id,
        merchant_id=req.merchant_id,
        message=req.message.strip(),
        store=store,
    )


@app.get("/api/campaigns")
def list_campaigns(merchant_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
    """List campaigns where merchant_id is owner or invited partner."""
    store = get_store()
    if merchant_id is not None and not store.get_merchant(merchant_id):
        raise HTTPException(status_code=404, detail=f"Unknown merchant_id '{merchant_id}'.")

    items = store.campaigns
    if merchant_id:
        items = [
            c for c in items
            if c.get("merchant_id") == merchant_id or c.get("partner_merchant_id") == merchant_id
        ]
    return [_public_campaign(c, store) for c in reversed(items)]


@app.post("/api/campaigns/{campaign_id}/partner-response")
def partner_response(campaign_id: str, req: PartnerResponseRequest) -> dict[str, Any]:
    """Allow the invited partner merchant to accept or decline a joint campaign."""
    store = get_store()
    campaigns = list(store.campaigns)
    target = next((c for c in campaigns if c.get("id") == campaign_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found.")

    if target.get("status") != "pending_partner":
        raise HTTPException(status_code=400, detail=f"Campaign status is '{target.get('status')}', not pending_partner.")

    if target.get("partner_merchant_id") != req.merchant_id:
        raise HTTPException(status_code=403, detail="Only the invited partner merchant can respond.")

    target["status"] = "approved" if req.accept else "partner_declined"
    target["partner_responded_at"] = _now_iso()
    store.save_campaigns(campaigns)
    return _public_campaign(target, store)


@app.post("/api/campaigns/{campaign_id}/simulate")
def simulate_campaign(campaign_id: str) -> dict[str, Any]:
    """Simulate launch results for an approved campaign deterministically by campaign ID."""
    store = get_store()
    campaigns = list(store.campaigns)
    target = next((c for c in campaigns if c.get("id") == campaign_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found.")

    if target.get("status") != "approved":
        raise HTTPException(
            status_code=400,
            detail=f"Only approved campaigns can be simulated (current status: '{target.get('status')}').",
        )

    rng = random.Random(campaign_id)
    forecast = target["forecast"]
    expected = forecast["expected"]
    low_red = int(forecast["low"]["redemptions"])
    high_red = int(forecast["high"]["redemptions"])

    raw_size = target.get("_segment_raw_size")
    if raw_size is None:
        seg_size = target["segment"]["size"]
        raw_size = int(seg_size) if isinstance(seg_size, int) else 4
    sent = max(1, int(raw_size))
    opened = max(1, min(sent, int(round(sent * rng.uniform(0.45, 0.70)))))
    redeemed_raw = rng.randint(min(low_red, high_red), max(low_red, high_red))
    redeemed = max(0, min(opened, redeemed_raw))

    exp_red = max(1, int(expected["redemptions"]))
    merchant = store.get_merchant(target["merchant_id"])
    unit_rev = (expected["revenue_pkr"] / exp_red) if expected["redemptions"] > 0 else float(merchant["avg_bill_pkr"] if merchant else 0)
    unit_cost = (expected["discount_cost_pkr"] / exp_red) if expected["redemptions"] > 0 else 0.0

    revenue_pkr = int(round(redeemed * unit_rev))
    discount_cost_pkr = int(round(redeemed * unit_cost))
    net_gain_pkr = revenue_pkr - discount_cost_pkr

    target["results"] = {
        "sent": k_anon(sent),
        "opened": k_anon(opened),
        "redeemed": k_anon(redeemed),
        "revenue_pkr": revenue_pkr,
        "discount_cost_pkr": discount_cost_pkr,
        "net_gain_pkr": net_gain_pkr,
        "simulated_at": _now_iso(),
    }
    target["status"] = "completed"
    store.save_campaigns(campaigns)
    return _public_campaign(target, store)


@app.post("/api/reset")
def reset_demo() -> dict[str, str]:
    """Clear campaigns.json and all in-memory sessions/drafts/segments for a clean demo."""
    store = get_store()
    store.reset_campaigns()
    agent.clear_sessions()
    return {"status": "ok"}
