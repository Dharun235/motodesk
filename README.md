# MotoDesk

**A voice AI front desk for multi-brand bike showrooms.** Call the showroom's number and Maya picks up. She answers what callers actually ask all day: *which bikes are in stock, what colours, on-road price, mileage, EMI, offers.* Then she gets work done: books test rides, texts the details, logs the lead for the sales team, and hands over to a salesperson when a human is needed. She switches between **English, Tamil, and Hindi** mid-call.

Built for the [Twilio Voice AI Hackathon](https://twilio.devpost.com/), Track 1 (The Voice AI Agent).

## Why

A multi-brand two-wheeler showroom in India gets enquiry calls all day: "Is Activa available in blue?", "Pulsar on-road price?", "EMI for Jupiter with 20k down?" Staff on the floor can't answer every ring, so callers drop off and the sale goes to the next showroom. MotoDesk answers every call instantly, in the caller's language, from the showroom's live stock list, and turns each call into a booking or a lead.

## What it does

| Caller says | Maya does |
|---|---|
| "Scooters under one lakh?" | `search_bikes` across all brands, cheapest first |
| "Activa in blue available?" | `bike_details`: variants, on-road price, colours in and out of stock, current offers |
| "EMI with twenty thousand down, two years?" | `emi_quote` at the showroom's loan rate |
| "Can I ride it Saturday evening?" | `book_test_ride`: checks the slot, stores it, alerts the owner by SMS |
| "Send me that" | `send_sms` to the caller: bike, price, booking, address |
| "Tamil-la pesalaama?" | `switch_language`: speech recognition and voice switch live |
| "Can you do a better price?" | `transfer_to_staff`: the call is dialled through to a salesperson |
| (end of any interested call) | `save_lead`: name, interest, budget, hot/warm/cold, notes |

Returning callers are recognised by phone number, so Maya can say "last time you asked about the Ntorq". The owner sees every lead and test ride at `/leads`.

## How it works

```mermaid
flowchart LR
    Caller((Caller)) -- PSTN --> Twilio[Twilio number]
    Twilio -- "POST /voice" --> App[FastAPI app]
    App -- "TwiML Connect/ConversationRelay" --> Twilio
    Twilio <-- "WebSocket /ws: text in, tokens out<br/>(STT, TTS, barge-in by Conversation Relay)" --> App
    App <-- "streaming + function calling" --> LLM[Google Gemini 3.5 Flash-Lite]
    App --- DB[(showroom.json<br/>SQLite leads, test rides)]
    App -- "SMS (Twilio REST)" --> Caller
    App -- "end + handoffData then POST /handoff, Dial" --> Staff((Salesperson))
```

- **Twilio Conversation Relay** handles speech-to-text, text-to-speech (ElevenLabs voices, Deepgram/Google STT), turn-taking, and barge-in. Three `<Language>` entries (en-IN, hi-IN, ta-IN) let the agent switch language with one WebSocket message.
- **Gemini** streams its reply token by token straight into Conversation Relay, so speech starts before the answer is finished. Tools run between turns; Maya says a few words ("one moment, let me check") before each lookup so the line is never silent.
- **Interruptions:** when the caller talks over Maya, the in-flight generation is cancelled and the next turn tells the model exactly what the caller heard before cutting in. History is append-only.
- **Handoff:** the agent ends the Conversation Relay session with `handoffData`; Twilio calls `/handoff`, which `<Dial>`s the salesperson.

Code map (about 550 lines):

| File | Role |
|---|---|
| `motodesk/app.py` | `/voice` TwiML, `/ws` Conversation Relay socket, `/handoff`, `/leads` |
| `motodesk/agent.py` | One call: system prompt, Gemini streaming tool loop, barge-in, call control |
| `motodesk/tools.py` | Tool schemas and implementations |
| `motodesk/store.py` | Showroom JSON + SQLite |
| `motodesk/cli.py` | Text-mode chat with the same agent |
| `motodesk/dev.py` | `motodesk-dev`: tunnel + Twilio webhook + server |
| `data/showroom.json` | Bikes, variants, prices, stock, offers, hours, slots (sample data) |

## Run it

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), a Twilio account upgraded with the hackathon promo code (Conversation Relay is not on free trial), and a free Gemini API key.

```bash
uv sync
cp .env.example .env   # fill in keys
```

Get a free Gemini key at https://aistudio.google.com/apikey and set `GEMINI_API_KEY` in `.env`. The free tier has daily limits and Google may use free-tier prompts to improve its models.

**1. Try it in text first** (no call minutes spent):

```bash
uv run motodesk-chat
```

**2. Put it on the phone:**

```bash
brew install cloudflared   # once
uv run motodesk-dev
```

This opens a free cloudflared tunnel, points your Twilio number's voice webhook at it, and starts the server. Call the number. (Deployed elsewhere instead? Set the number's webhook to `https://<your-host>/voice`, HTTP POST.)

Leads dashboard: `https://<tunnel-host>/leads` (any username, `DASHBOARD_PASSWORD`).

**Tests:** `uv run pytest -q` (no network; Gemini is replaced by a scripted stream).

## Use it for your showroom

Edit `data/showroom.json`: name, address, hours, slots, loan rate, offers, and the bike list with variants, ex-showroom prices, and stock per colour. No code changes. The bundled data is a **fictional sample showroom with placeholder prices**.

## Notes

- Model: `gemini-3.5-flash-lite` at `THINKING_LEVEL=low` for fast first tokens; set `MODEL`/`THINKING_LEVEL` in `.env`.
- Webhook and WebSocket requests are verified with `X-Twilio-Signature` whenever `TWILIO_AUTH_TOKEN` is set.
- SMS to Indian numbers needs DLT registration; until then use the SMS feature with non-Indian test numbers.

## License

MIT
