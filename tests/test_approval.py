"""Tests for server-enforced approval, partner responses, and simulation using a temp data dir."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import agent
import data_store
import main
import tools
from data_store import DataStore


def _make_temp_store(tmp_path: Path) -> DataStore:
    src = Path(__file__).resolve().parent.parent / "data"
    dst = tmp_path / "data"
    shutil.copytree(src, dst)
    (dst / "campaigns.json").write_text("[]", encoding="utf-8")
    store = DataStore(data_dir=dst)
    data_store.set_store(store)
    agent.clear_sessions()
    return store


def test_approve_without_draft_writes_nothing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store = _make_temp_store(tmp_path)
    with TestClient(main.app) as client:
        resp = client.post(
            "/api/chat",
            json={"session_id": "sess-1", "merchant_id": "m01", "message": "approve"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "no campaign waiting" in body["reply"].lower()
        assert body["cards"] == []
        assert store.campaigns == []


def test_approve_with_draft_writes_one_campaign_and_simulates(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store = _make_temp_store(tmp_path)
    aud = tools.find_audience("m01", "fill_slow_slot", store=store)
    draft = tools.propose_campaign(
        merchant_id="m01",
        segment_id=aud["segment_id"],
        offer_type="bogo",
        value=1,
        min_bill=2000,
        message_en="Lunch at Savour Karahi House: Buy 1 Get 1 free this Tuesday!",
        message_roman_urdu="Is Tuesday Savour Karahi House aayein, 1 par 1 free!",
        valid_days=["Tue", "Wed"],
        session_id="sess-2",
        store=store,
    )
    assert "error" not in draft

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/chat",
            json={"session_id": "sess-2", "merchant_id": "m01", "message": "approve"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["cards"]) == 1
        assert body["cards"][0]["type"] == "campaign"
        cmp_id = body["cards"][0]["data"]["id"]
        assert body["cards"][0]["data"]["status"] == "approved"
        assert len(store.campaigns) == 1

        sim_resp = client.post(f"/api/campaigns/{cmp_id}/simulate")
        assert sim_resp.status_code == 200
        sim_data = sim_resp.json()
        assert sim_data["status"] == "completed"
        assert "results" in sim_data
        assert "net_gain_pkr" in sim_data["results"]


def test_partner_collab_approval_and_response(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store = _make_temp_store(tmp_path)
    aud = tools.find_audience("m01", "new_customers", store=store)
    partner_id = tools.partner_match("m01", store=store)["partners"][0]["partner_id"]
    draft = tools.propose_campaign(
        merchant_id="m01",
        segment_id=aud["segment_id"],
        offer_type="percent_off",
        value=25,
        min_bill=2000,
        message_en="Savour Karahi House + partner offer: 25% off for members!",
        message_roman_urdu="Savour Karahi House aur partner offer: 25% off paayein!",
        partner_merchant_id=partner_id,
        session_id="sess-3",
        store=store,
    )
    assert "error" not in draft

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/chat",
            json={"session_id": "sess-3", "merchant_id": "m01", "message": "approve"},
        )
        assert resp.status_code == 200
        cmp_data = resp.json()["cards"][0]["data"]
        cmp_id = cmp_data["id"]
        assert cmp_data["status"] == "pending_partner"

        # Non-partner cannot respond
        wrong = client.post(
            f"/api/campaigns/{cmp_id}/partner-response",
            json={"merchant_id": "m01", "accept": True},
        )
        assert wrong.status_code == 403

        # Partner accepts
        acc = client.post(
            f"/api/campaigns/{cmp_id}/partner-response",
            json={"merchant_id": partner_id, "accept": True},
        )
        assert acc.status_code == 200
        assert acc.json()["status"] == "approved"
