# MotoDesk

**A voice AI front desk for multi-brand bike showrooms.** Tap "Talk to Maya" on the showroom's page (or call its number) and Maya answers. She handles what callers ask all day: *which bikes are in stock, what colours, on-road price, EMI, exchange, offers.* Then she gets work done: books test rides, texts the details, remembers the caller for next time, writes up every call for the sales team, and hands over to a salesperson when a human is needed. She speaks **English, Tamil, Hindi, and the Tanglish mix** callers actually use.

Built for the [Twilio Voice AI Hackathon](https://twilio.devpost.com/), Track 1 (The Voice AI Agent).

## Why

A multi-brand two-wheeler showroom in India gets enquiry calls all day: "Activa blue colour irukka?", "Pulsar on-road evlo?", "EMI for Jupiter with 20k down?" Staff on the floor can't answer every ring, so callers drop off and the sale goes to the next showroom. MotoDesk answers every caller instantly, in their language, from the showroom's live stock list, and turns each call into a booking or a lead.

## What it does

| Caller says | Maya does |
|---|---|
| "Scooters under one lakh?" | `search_bikes` across all brands, cheapest first |
| "Activa in blue available?" | `bike_details`: variants, on-road price, colours in and out of stock, offers |
| "EMI evlo varum, twenty thousand down, two years?" | `emi_quote` at the showroom's loan rate |
| "Pazhaya vandi exchange pannalaama?" | Explains how exchange is valued and what documents to bring (researched knowledge) |
| "Can I ride it Saturday evening?" | `book_test_ride`: checks the slot, stores it, alerts the owner |
| "Send me that" | `send_sms` to the caller: bike, price, booking, address |
| "Can you do a better price?" | `transfer_to_staff`: the call goes through to a salesperson |
| (after every call) | **Memory:** Gemini writes a summary (name, interest, budget, hot/warm/cold, follow-up). Next time that caller rings, Maya picks up where they left off. |

The owner sees every call summary and test ride at `/leads`.

## How it works

```mermaid
flowchart LR
    Browser((Browser<br/>Talk to Maya)) -- "WebSocket /talk<br/>16 kHz PCM" --> App[FastAPI app]
    Phone((Phone caller)) -- PSTN --> Twilio[Twilio number] -- "Media Streams /stream<br/>8 kHz mu-law" --> App
    App <-- "Live API: audio both ways,<br/>function calling, barge-in" --> Live[Gemini Live]
    App --- DB[(showroom.json, knowledge.md<br/>SQLite: calls, test rides)]
    App -. after call .-> Sum[Gemini Flash-Lite<br/>call summary = memory]
```

- **Gemini Live** is speech-to-speech: it hears the caller, detects when they stop or interrupt, calls our tools, and speaks the answer, in any of 70+ languages. One model, no separate STT/TTS.
- **Two doors, one brain.** The browser page streams mic audio straight to our server (free, works on any phone browser). A Twilio phone number uses **Media Streams**; `motodesk/audio.py` converts its 8 kHz mu-law to Gemini's PCM and back. Both feed the same `Call`.
- **Barge-in:** when the caller talks over Maya, Gemini stops and the app clears audio already queued in the browser or at Twilio.
- **Hang-up and transfer** wait until the goodbye has actually played (browser: playback queue; phone: a Media Streams `mark`), then the phone call is redirected to `<Dial>` or `<Hangup/>`.
- **Knowledge:** `data/knowledge.md` holds researched Tamil Nadu buying facts (road tax slabs, insurance rules, registration, finance norms, exchange, service, EV subsidy, common Tanglish phrasing). Prices and stock always come from tools, never from memory.
- **Guard rails:** a per-call time limit (`MAX_CALL_SECONDS`), Twilio signature checks, no full phone numbers in logs, owner dashboard behind a password.

| File | Role |
|---|---|
| `motodesk/app.py` | `/` talk page, `/talk` browser socket, `/voice` + `/stream` Twilio phone line, `/leads` dashboard |
| `motodesk/agent.py` | One call: persona and knowledge prompt, Gemini Live session, tools, barge-in, end/transfer |
| `motodesk/memory.py` | Post-call summary stored per caller; read back at the next call |
| `motodesk/audio.py` | mu-law and sample-rate conversion for the phone line |
| `motodesk/tools.py` | Search, details, EMI, test-ride booking, SMS |
| `motodesk/store.py` | Showroom JSON + SQLite (calls, test rides) |
| `motodesk/web/index.html` | The Talk to Maya page |
| `data/` | `showroom.json` (sample stock and prices), `knowledge.md` (researched domain facts) |

## Run it

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/) and a **free** Gemini API key (https://aistudio.google.com/apikey). Twilio is optional: only the phone number needs it.

```bash
uv sync
cp .env.example .env   # set GEMINI_API_KEY
```

**1. Text mode** (same brain, typed):

```bash
uv run motodesk-chat
```

**2. Talk to Maya in your browser** (free):

```bash
uv run uvicorn motodesk.app:app --port 8080
```

Open http://localhost:8080 and press *Start call*. Headphones help.

**3. Share it publicly / add a phone number:**

```bash
brew install cloudflared   # once
uv run motodesk-dev
```

This opens a free cloudflared tunnel and prints a public `https://…trycloudflare.com` link anyone can open on their phone. If `TWILIO_PHONE_NUMBER` is set, it also points that number's voice webhook at the tunnel. Dashboard: `/leads` (any username, `DASHBOARD_PASSWORD`).

**Tests:** `uv run pytest -q` (offline; Gemini Live is replaced by a scripted session).

## Use it for your showroom

Edit `data/showroom.json` (name, address, hours, slots, loan rate, offers, bikes with variants, ex-showroom prices and stock per colour) and `data/knowledge.md`. No code changes. The bundled showroom is **fictional with placeholder prices**.

## Cost

Gemini's free tier covers the Live voice model and summaries (with daily limits; Google may use free-tier data to improve its models). The browser channel and cloudflared tunnel are free. A Twilio phone number costs per minute, only if you add one.

## Notes

- SMS needs a funded Twilio account; without one, texts are skipped and logged. SMS to Indian numbers also needs DLT registration.
- Models: `LIVE_MODEL` (default `gemini-3.8-live`) and `MODEL` for summaries (default `gemini-3.5-flash-lite`).

## License

MIT
