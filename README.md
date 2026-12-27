# MotoDesk

**A voice AI front desk for multi-brand bike showrooms.** Call the showroom's number and Maya answers. She handles what callers ask all day: *which bikes are in stock, what colours, on-road price, EMI, exchange, offers.* Then she gets work done: books test rides, texts the details, remembers the caller for next time, writes up every call for the sales team, and hands over to a salesperson when a human is needed. She speaks Tamil (set `LANGUAGE` to switch; Gemini Live also supports English and Hindi).

Built for the [Twilio Voice AI Hackathon](https://twilio.devpost.com/), Track 1 (The Voice AI Agent).

## Why

A multi-brand two-wheeler showroom in India gets enquiry calls all day: "Is Activa there in blue?", "Pulsar on-road price?", "EMI for Jupiter with 20k down?" Staff on the floor can't answer every ring, so callers drop off and the sale goes to the next showroom. MotoDesk answers every caller instantly, from the showroom's live stock list, and turns each call into a booking or a lead.

## What it does

| Caller says | Maya does |
|---|---|
| "Scooters under one lakh?" | `search_bikes` across all brands, cheapest first |
| "Activa in blue available?" | `bike_details`: variants, on-road price, colours in and out of stock, offers |
| "EMI with twenty thousand down, two years?" | `emi_quote` at the showroom's loan rate |
| "Which scooter for my wife, around one lakh?" | `recommend_bikes`: top three for the need and budget, with reasons |
| "2019 Splendor, forty thousand km, what will you give?" | `exchange_estimate`: a value range from age, km and condition, plus documents to bring |
| "Can I ride it Saturday evening?" | `book_test_ride`, only after reading the details back and getting a yes |
| "Move my test ride to Sunday" / "cancel it" | `my_test_rides`, `change_test_ride`, `cancel_test_ride` (only the caller who booked it) |
| "Is it there in red?" (it isn't) | `notify_when_in_stock`: waitlist so staff call when it arrives |
| "Can you do a better price?" | `request_callback` for a salesperson (or `transfer_to_staff` live, on a phone line) |
| "Send me that" | `send_sms` (phone line only) |
| (after every call) | **Memory:** Gemini writes a summary (name, interest, budget, hot/warm/cold, follow-up). Next time that caller rings, Maya picks up where they left off. |

The owner sees call summaries, test rides, callback requests and the waitlist at `/leads` and in a Google Sheet.

## How it works

```mermaid
flowchart LR
    Phone((Phone caller)) -- PSTN --> Twilio[Twilio number] -- "Agent Connect /twiml + /ws<br/>8 kHz mu-law" --> App
    App <-- "Live API: audio both ways,<br/>function calling, barge-in" --> Live[Gemini Live]
    App --- DB[(showroom.json, knowledge.md<br/>SQLite: calls, test rides)]
    App -. after call .-> Sum[Gemini Flash-Lite<br/>call summary = memory]
```

- **Gemini Live** is speech-to-speech: it hears the caller, detects when they stop or interrupt, calls our tools, and speaks the answer, in any of 70+ languages. One model, no separate STT/TTS.
- **The call path:** built on [Twilio Agent Connect](https://www.twilio.com/docs/conversations/agent-connect) (TAC). A caller dials the Twilio number; Twilio posts to TAC's `/twiml`, which answers with `<Connect><Stream>`, so the call's audio flows over TAC's `/ws` WebSocket to MotoDesk's TAC voice provider (`motodesk/voice.py`), which bridges it to Gemini Live. Both routes reject requests without a valid Twilio signature. Calls Maya places go out through the same channel. `motodesk/audio.py` converts Twilio's 8 kHz mu-law to Gemini's PCM and back.
- **From a browser:** `/talk` uses the [Twilio Voice JavaScript SDK](https://www.twilio.com/docs/voice/sdks/javascript). `TALK_PASSWORD` buys a 15-minute access token that can only dial Maya's TwiML app; the call then takes the same `/twiml` and `/ws` path, limits and memory as a phone call.
- **Spend cutoff:** a Twilio usage trigger posts to `/spend` when a day's spend passes the alert; Maya then takes no more calls that day.
- **Barge-in:** when the caller talks over Maya, Gemini stops and the app clears the audio already queued at Twilio.
- **Hang-up and transfer** wait until the goodbye has actually played (a Media Streams `mark`), then the call is redirected to `<Dial>` (the salesperson) or `<Hangup/>`.
- **Knowledge:** `data/knowledge.md` holds researched Tamil Nadu buying facts (road tax slabs, insurance rules, registration, finance norms, exchange, service, EV subsidy). Prices and stock always come from tools, never from memory.
- **Guard rails:**
  - Staff handoff (`STAFF_PHONE`): Maya puts the caller through to a salesperson.
  - Bookings, changes and cancellations need the caller's confirmed yes (`caller_confirmed`); only the caller who booked can change one.
  - Limits that keep usage inside Gemini's free tier and the Twilio budget: per call (`MAX_CALL_SECONDS`), per caller per day (`PERSON_MINUTES`, `CALLS_PER_DAY`), all callers per day (`DAILY_MINUTES`), and simultaneous calls (`MAX_CONCURRENT_CALLS`). Over a limit, the caller hears a short Tamil message and the call ends. Maya knows the limits and the time left in the call.
  - Twilio signature checks, no full phone numbers in logs, dashboard behind a password.

| File | Role |
|---|---|
| `motodesk/app.py` | Mounts the Agent Connect phone routes, `/leads` dashboard, `/` shows the number |
| `motodesk/voice.py` | Twilio Agent Connect voice provider: Media Stream <-> one Gemini Live `Call`, greeting, hang-up/transfer |
| `motodesk/browser.py` | `/talk`: call Maya from a browser (Voice JS SDK), behind `TALK_PASSWORD` |
| `motodesk/limits.py` | Daily call limits per caller and in total |
| `motodesk/phone.py` | `motodesk-phone point` (set the number's webhook and the browser app), `motodesk-phone alert 2` (daily spend cutoff) and `motodesk-phone call +91…` (Maya calls out) |
| `motodesk/agent.py` | One call: persona and knowledge prompt, Gemini Live session, tools, barge-in, end/transfer |
| `motodesk/memory.py` | Post-call summary stored per caller; read back at the next call |
| `motodesk/audio.py` | mu-law and sample-rate conversion for the phone line |
| `motodesk/tools.py` | Search, recommend, details, EMI, exchange, test rides, waitlist, callbacks, SMS |
| `motodesk/eval.py` | Scripted calls against the real model |
| `motodesk/store.py` | Showroom JSON + SQLite (calls, test rides, callbacks, waitlist) |
| `motodesk/sheets.py` | Mirrors those tables to Google Sheets and restores them at startup |
| `data/` | `showroom.json` (sample stock and prices), `knowledge.md` (researched domain facts) |

## Run it

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), a **free** Gemini API key (https://aistudio.google.com/apikey) and a Twilio account with a voice number.

```bash
uv sync
cp .env.example .env   # set GEMINI_API_KEY
```

**1. Text mode** (same brain, typed):

```bash
uv run motodesk-chat
```

**2. Call it from a real phone, running on your laptop:**

```bash
brew install cloudflared   # once
uv run motodesk-dev
```

This opens a free cloudflared tunnel, points `TWILIO_PHONE_NUMBER`'s voice webhook at it, and starts the server. Call the number. Dashboard: the printed link + `/leads` (any username, `DASHBOARD_PASSWORD`).

**Tests:** `uv run pytest -q` (offline; Gemini Live is replaced by a scripted session).

**Scripted calls:** `uv run motodesk-eval` plays nine caller scenarios against the real model (stock, EMI, recommendation, exchange, booking with and without a yes, change of mind, waitlist, human handoff) and checks the tools used and the database.

## Host it for free

1. **Storage in Google Sheets** (survives restarts; the owner reads leads in the Sheets app). In Google Cloud Console: create a project, enable the *Google Sheets API*, create a *service account*, add a JSON key. Create an empty Google Sheet and share it with the service account's `client_email` as Editor. Set `GOOGLE_SERVICE_ACCOUNT_JSON` (the key file's contents on one line) and `SHEET_ID` (the long id in the sheet's URL). Tabs `calls`, `test_rides`, `callbacks`, `waitlist` are created on first write.
2. **Render free web service.** On render.com: *New > Blueprint*, pick this repo; `render.yaml` sets everything except the secrets (`GEMINI_API_KEY`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`, `DASHBOARD_PASSWORD`, `TALK_PASSWORD`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_API_KEY`, `TWILIO_API_SECRET`, `TWILIO_PHONE_NUMBER`, `STAFF_PHONE`). You get `https://motodesk-….onrender.com`.
3. **Point the number at it.** With the Twilio keys in `.env`, run `uv run motodesk-phone point` (or in the console set *A call comes in* to Webhook `https://motodesk-….onrender.com/twiml`, HTTP POST). `uv run motodesk-phone call +91…` has Maya ring someone instead, which is free for them to answer.
4. **Keep it awake.** Free services sleep after 15 idle minutes and take about a minute to wake. A free cron-job.org job that opens `/health` every 10 minutes keeps it ready.

## Use it for your showroom

Edit `data/showroom.json` (name, address, hours, slots, loan rate, offers, bikes with variants, ex-showroom prices and stock per colour) and `data/knowledge.md`. No code changes. The bundled showroom is **fictional with placeholder prices**.

## Cost

Gemini's free tier covers the Live voice model and summaries (with daily limits; Google may use free-tier data to improve its models). Render, Google Sheets and cloudflared are free. Twilio charges for the number each month and per call minute; the daily limits cap that spend.

## Notes

- SMS needs a funded Twilio account; without one, texts are skipped and logged. SMS to Indian numbers also needs DLT registration.
- Models: `LIVE_MODEL` (default `gemini-3.8-live`) and `MODEL` for summaries (default `gemini-3.5-flash-lite`).

## License

MIT
