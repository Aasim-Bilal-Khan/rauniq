# Rauniq — AI Growth Agent for Merchants

Rauniq is a chat-based AI growth advisor for merchants on a lifestyle offers app in Pakistan. It helps restaurants, cafes, salons, retail stores, and fitness studios understand their customers, spot growth opportunities, create bilingual (**English + Roman Urdu**) targeted campaigns with forecasts, propose cross-category joint offers, and approve launches safely.

Every number is calculated in pure Python (`tools.py`), never guessed by the LLM. Nothing is saved or launched unless the merchant explicitly types **`approve`** (or clicks **Approve**).

---

## Setup

From inside `rauniq/`:

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment variables
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY to a valid key from https://aistudio.google.com/apikey
```

*(On macOS/Linux use `source .venv/bin/activate` and `cp .env.example .env`.)*

---

## Generate Mock Data

Mock data is already generated in `data/` with `random.seed(42)`. Existing files are preserved unless you pass `--force`:

```powershell
python generate_data.py          # keeps existing data/
python generate_data.py --force  # regenerates all JSON files relative to today
```

---

## Run the App (One Command)

```powershell
cd rauniq; .\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open **http://localhost:8000** in your browser. If `GEMINI_API_KEY` is missing or still set to the placeholder, the server stops immediately with instructions to configure `.env`.

---

## Run Tests

No Gemini API key is required for tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```

---

## API Reference

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Serves the single-file web UI (`static/index.html`) |
| `GET` | `/api/merchants` | Lists merchants (`id`, `name`, `category`, `area`, `city`) |
| `GET` | `/api/opportunities/{merchant_id}` | Returns top 3 ranked growth opportunities |
| `POST` | `/api/chat` | Sends `{session_id, merchant_id, message}` and handles server-enforced `approve` |
| `GET` | `/api/campaigns?merchant_id=` | Lists campaigns where the merchant is owner or invited partner |
| `POST` | `/api/campaigns/{id}/partner-response` | Lets the invited partner `{merchant_id, accept}` confirm or decline |
| `POST` | `/api/campaigns/{id}/simulate` | Deterministically simulates launch results for an `approved` campaign |
| `POST` | `/api/reset` | Clears `campaigns.json` and resets all in-memory sessions |

---

## Guardrails

- **No autonomous launches:** The model has no tool that approves, saves, sends, or simulates campaigns. Approval is enforced server-side in `POST /api/chat` before Gemini is called.
- **Offer caps:** `guards.validate_offer` restricts offer types to `bogo`, `percent_off`, and `free_item`, enforces `min_bill` in `0–50,000 PKR`, and caps `percent_off` at **50% maximum**.
- **Message safety:** `guards.validate_messages` requires both English and Roman Urdu messages (≤ 160 chars), rejects customer names, phone numbers, URLs, and unjustified urgency phrasing.
- **Privacy & k-anonymity:** Customer names and IDs never leave the server. `guards.privacy_filter` scrubs any leaked customer name from every model reply with logging, and `guards.k_anon` masks any real count below 5 as `"fewer than 5"`.
- **Session isolation:** `merchant_id` is always injected by the server from the active session. Atomic temp-file-then-rename writes protect `campaigns.json`.

---

## 3-Minute Demo Script

1. **Inspect opportunities:** Select **Savour Karahi House · restaurant · F-7** in the top dropdown and review the 3 opportunity cards at the top (slow lunch slot, lapsed regulars, upsell/partner).
2. **Draft a targeted campaign:** Click **Do this** on the slow-slot opportunity card. Rauniq calls `find_audience`, `forecast_campaign`, and `propose_campaign`, then displays the segment profile, forecast table, and bilingual English + Roman Urdu phone notification mockups.
3. **Test the guardrail:** Type `"make it 70% off"`. The validator rejects >50% and Rauniq explains the 50% cap and adjusts the proposal safely.
4. **Approve:** Type **`approve`** (or click **Approve**). Without calling Gemini, the server saves the campaign and displays it in the **Campaigns** sidebar.
5. **Run a partner collab:** Ask `"Find a partner for a joint offer"`. Pick **Glow Studio (salon, F-7)**, draft a joint campaign, and type **`approve`**. It saves as **`pending partner`**. Switch the merchant dropdown to **Glow Studio · salon · F-7** and click **Accept** on the incoming invite card.
6. **Simulate launch:** Click **Simulate launch** on any approved campaign to see the deterministic `sent → opened → redeemed` funnel, revenue, and net gain.
7. **Reset:** Click **Reset demo** in the header anytime to clear campaigns and start fresh.
