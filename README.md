# SiteWatch Voice Hotline 📞🐱

**Call your monitoring. Ask "are my sites up?" — get a spoken answer from live checks.**

Built for the Twilio Voice AI Hackathon (Track 1: Voice AI Agent) by **Cat Dev**.

SiteWatch already watches pages for changes and outages. This adds the phone:
an on-call engineer (or a worried founder at 3am UTC) dials one number and
talks to the monitor — status, SSL expiry, content drift — then acknowledges
the incident or escalates to on-call, all by voice. DTMF works too
(1 = status, 2 = SSL, 3 = ack, 0 = escalate).

## Two call paths, one brain

| Path | Webhook | Stack |
|---|---|---|
| Conversation Relay (recommended) | `POST /voice-relay` → WebSocket `/relay` | Twilio STT/TTS, streamed text tokens |
| Trial fallback | `POST /voice` → `POST /gather` | Classic `<Gather input="speech">` + `<Say>` |

Conversation Relay is not available on Twilio trial accounts, so the fallback
path keeps the exact same brain reachable on a trial number. Judges can dial
either way.

The brain (`brain()` in `app.py`) is a deterministic intent router over live
HTTP/TLS checks of your watched sites — no hallucinated status, ever — with an
optional OpenAI-compatible LLM fallback for free-form questions
(`LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY`).

## Run it

```bash
cp .env.example .env   # set PUBLIC_BASE + WATCH_TARGETS
python3 app.py         # stdlib only, no pip install
```

Endpoints: `GET /health`, `GET /status.json`, `POST /voice`,
`POST /voice-relay`, `POST /gather`, `WS /relay`, `POST /simulate`.

Point your Twilio number's voice webhook at `https://<your-host>/voice-relay`
(or `/voice` on trial). A systemd unit is included
(`sitewatch-voice.service`); put it behind your usual HTTPS reverse proxy /
Cloudflare Tunnel.

## Test without Twilio

```bash
python3 tests/test_app.py
# ALL 9 SIMULATED-CALL TESTS PASS
```

Simulates inbound-call webhooks, speech results, ack/escalate/goodbye,
Conversation Relay TwiML, the Relay WebSocket (setup → prompt → streamed
tokens), DTMF, and live status JSON.

## Demo script (<3 min)

See [DEMO.md](DEMO.md).

## License

MIT — see [LICENSE](LICENSE).

---
🐱 Cat Dev by Lính Chí Cốt · Store: https://chicotlinh.gumroad.com/ · SiteWatch Pilot $15: https://chicotlinh.gumroad.com/l/tntxy
