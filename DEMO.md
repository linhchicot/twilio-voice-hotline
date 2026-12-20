# Demo script — SiteWatch Voice Hotline (<3:00)

Human narration only, per contest rules. Screen: phone dialing + dashboard/status page.

- **0:00** "This is SiteWatch. It watches websites for outages and silent page
  changes. Tonight it answers the phone." *(dial the number, speaker on)*
- **0:15** Agent greets with live summary. Caller: **"Are my sites up?"**
  Agent reads each site: up/down, HTTP code, response time — from a check run
  seconds ago, not a script.
- **0:45** Caller: **"When does the SSL certificate expire?"**
  Agent answers days remaining per site.
- **1:05** Caller: **"Any content changes?"** Agent reads content fingerprints;
  explain drift alerts fire when a fingerprint moves.
- **1:30** Caller: **"Ack."** Agent confirms, re-alerts stop.
  Caller: **"Actually, escalate."** Agent pages on-call.
- **1:55** Show the architecture slide: Twilio Conversation Relay WebSocket
  (trial fallback: Gather+Say), stdlib Python brain, live HTTP/TLS checks,
  optional LLM fallback. Mention DTMF keys for noisy rooms.
- **2:25** "One number, spoken answers, no dashboard login at 3am UTC.
  Code is open source, MIT." Show repo + store link. End.

Fallback if no live number yet: run `python3 tests/test_app.py` on camera —
9 simulated-call tests — then narrate the same flow over the test output.
Do not present simulation as a live call.
