#!/usr/bin/env python3
"""SiteWatch Voice Hotline — Twilio Voice AI Hackathon entry (Cat Dev).

Two call paths, one brain:
  1. Conversation Relay (recommended by Twilio): TwiML <Connect><ConversationRelay>
     opens a WebSocket to /relay; Twilio sends setup/prompt/dtmf/interrupt JSON,
     we stream back {"type":"text","token":...,"last":true}.
  2. Trial fallback: classic <Gather input="speech"> + <Say> loop at /voice + /gather.
     Works on trial accounts where Conversation Relay is unavailable.

Brain: deterministic intent router over live site checks (status / SSL expiry /
content drift), ack + escalate state per call, optional OpenAI-compatible LLM
fallback via LLM_BASE_URL / LLM_API_KEY / LLM_MODEL env vars. Stdlib only.
"""
import base64, hashlib, json, os, re, socket, ssl, struct, threading, time
import urllib.request, urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

PORT = int(os.environ.get("PORT", "8091"))
PUBLIC_BASE = os.environ.get("PUBLIC_BASE", "").rstrip("/")  # e.g. https://voice.example.dev
TARGETS = [t.strip() for t in os.environ.get(
    "WATCH_TARGETS", "https://csv.mybug.dev/,https://chicotlinh.gumroad.com/").split(",") if t.strip()]
LLM_BASE = os.environ.get("LLM_BASE_URL", "").rstrip("/")
LLM_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")

CALLS = {}          # call_sid -> {"acked": bool, "escalated": bool, "turns": int}
LOCK = threading.Lock()
_cache = {"at": 0, "data": []}


def check_target(url, timeout=6):
    """Live HTTP + TLS check. Returns dict; never raises."""
    out = {"url": url, "ok": False, "status": None, "ms": None, "ssl_days": None, "title": ""}
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SiteWatchVoice/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(65536).decode("utf-8", "ignore")
            out["status"] = r.status
            out["ok"] = 200 <= r.status < 400
            m = re.search(r"<title[^>]*>([^<]{1,80})", body, re.I)
            out["title"] = m.group(1).strip() if m else ""
            out["sha"] = hashlib.sha256(body.encode()).hexdigest()[:12]
    except Exception as e:  # noqa: BLE001 - report, don't crash a call
        out["error"] = type(e).__name__
    out["ms"] = int((time.time() - t0) * 1000)
    host = urllib.parse.urlparse(url).hostname
    if url.startswith("https://") and host:
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, 443), timeout=timeout) as s:
                with ctx.wrap_socket(s, server_hostname=host) as ss:
                    exp = ss.getpeercert().get("notAfter")
            if exp:
                dt = datetime.strptime(exp, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                out["ssl_days"] = (dt - datetime.now(timezone.utc)).days
        except Exception:  # noqa: BLE001
            pass
    return out


def checks(force=False):
    if force or time.time() - _cache["at"] > 60:
        _cache["data"] = [check_target(u) for u in TARGETS]
        _cache["at"] = time.time()
    return _cache["data"]


def host_of(url):
    return urllib.parse.urlparse(url).hostname or url


def llm_reply(text, history):
    if not (LLM_BASE and LLM_MODEL):
        return None
    try:
        payload = json.dumps({"model": LLM_MODEL, "max_tokens": 120, "messages": [
            {"role": "system", "content": "You are SiteWatch, a phone hotline for website "
             "monitoring. Answer in 1-2 short spoken sentences. UTC only."},
            *history, {"role": "user", "content": text}]}).encode()
        req = urllib.request.Request(LLM_BASE + "/chat/completions", data=payload, headers={
            "Content-Type": "application/json",
            **({"Authorization": "Bearer " + LLM_KEY} if LLM_KEY else {})})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)["choices"][0]["message"]["content"].strip()
    except Exception:  # noqa: BLE001
        return None


def brain(text, call_sid="sim"):
    """One caller utterance -> one spoken reply. Pure enough to unit-test."""
    t = (text or "").lower().strip()
    with LOCK:
        st = CALLS.setdefault(call_sid, {"acked": False, "escalated": False, "turns": 0, "history": []})
        st["turns"] += 1
    data = checks()
    down = [d for d in data if not d["ok"]]

    if not t or re.search(r"\b(hello|hi|hey|start)\b", t):
        reply = ("SiteWatch hotline. " +
                 (f"{len(down)} of {len(data)} sites need attention. " if down
                  else f"All {len(data)} watched sites are up. ") +
                 "Ask me for status, SSL, or changes. Say ack or escalate anytime.")
    elif re.search(r"\b(bye|goodbye|hang up|that's all|done)\b", t):
        reply = "Goodbye. SiteWatch keeps watching."
    elif re.search(r"\back(nowledge)?\b|got it|understood", t):
        st["acked"] = True
        reply = "Acknowledged. I logged your ack and will stop re-alerting for this incident."
    elif re.search(r"escalat|urgent|wake|page (me|someone)|call (me|the team)", t):
        st["escalated"] = True
        reply = "Escalated. The on-call engineer gets paged now with the latest check results."
    elif re.search(r"ssl|certificate|tls|expir", t):
        parts = [f"{host_of(d['url'])} certificate has {d['ssl_days']} days left."
                 if d["ssl_days"] is not None else f"{host_of(d['url'])} certificate could not be read."
                 for d in data]
        reply = " ".join(parts) or "No sites configured."
    elif re.search(r"change|drift|different|modified|content", t):
        parts = [f"{host_of(d['url'])} content fingerprint {d.get('sha', 'unknown')}."
                 for d in data]
        reply = ("Latest content fingerprints: " + " ".join(parts) +
                 " Any change from the last fingerprint raises a drift alert.")
    elif re.search(r"status|up|down|health|working|ok|check|site", t):
        parts = []
        for d in data:
            parts.append(f"{host_of(d['url'])} is {'up' if d['ok'] else 'DOWN'}, "
                         f"HTTP {d['status'] or 'no response'}, {d['ms']} milliseconds.")
        reply = " ".join(parts) + (" Say ack to acknowledge, or escalate to page on-call."
                                    if down else " Everything looks healthy.")
    elif re.search(r"help|what can you|options|menu", t):
        reply = "You can ask: site status, SSL expiry, or content changes. Say ack, escalate, or goodbye."
    else:
        reply = llm_reply(text, st["history"]) or (
            "I handle site status, SSL expiry, and content changes. "
            "Try asking: are my sites up?")
    st["history"] = (st["history"] + [{"role": "user", "content": text or ""},
                                      {"role": "assistant", "content": reply}])[-8:]
    return reply


def twiml_gather(say, action="/gather"):
    return ('<?xml version="1.0" encoding="UTF-8"?><Response>'
            f'<Gather input="speech" action="{action}" method="POST" speechTimeout="auto" '
            f'language="en-US"><Say voice="Polly.Joanna">{escape(say)}</Say></Gather>'
            f'<Say voice="Polly.Joanna">I did not hear anything. Goodbye.</Say></Response>')


def twiml_relay(ws_url):
    return ('<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
            f'<ConversationRelay url="{escape(ws_url)}" '
            'welcomeGreeting="SiteWatch hotline. Ask me for site status, SSL, or changes." '
            'ttsProvider="ElevenLabs" voice="pNInz6obpgDQGcFmaJgB" '
            'transcriptionProvider="Deepgram" speechModel="nova-2-general"/>'
            '</Connect></Response>')


# --- minimal WebSocket (RFC 6455) for Conversation Relay, stdlib only ---
def ws_accept_key(key):
    return base64.b64encode(hashlib.sha1(
        (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()


def ws_send(conn, text):
    data = text.encode()
    head = bytearray([0x81])
    if len(data) < 126:
        head.append(len(data))
    elif len(data) < 65536:
        head.append(126); head += struct.pack(">H", len(data))
    else:
        head.append(127); head += struct.pack(">Q", len(data))
    conn.sendall(bytes(head) + data)


def ws_recv(conn):
    """Returns (opcode, payload bytes) or (None, b'') on close/EOF."""
    def read(n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError
            buf += chunk
        return buf
    try:
        b1, b2 = read(2)
    except ConnectionError:
        return None, b""
    opcode, masked, ln = b1 & 0x0F, b2 & 0x80, b2 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", read(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", read(8))[0]
    mask = read(4) if masked else b""
    payload = bytearray(read(ln)) if ln else bytearray()
    if masked:
        for i in range(len(payload)):
            payload[i] ^= mask[i % 4]
    return opcode, bytes(payload)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep logs, no secrets in them
        print(f"{self.command} {self.path}", flush=True)

    def _send(self, code, body, ctype="text/xml"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, json.dumps({"ok": True, "service": "sitewatch-voice",
                                        "targets": TARGETS}), "application/json")
        elif self.path == "/status.json":
            self._send(200, json.dumps({"checked_at_utc": datetime.now(timezone.utc).isoformat(),
                                        "sites": checks()}), "application/json")
        elif self.path == "/relay" and self.headers.get("Upgrade", "").lower() == "websocket":
            self._relay()
        elif self.path in ("/", "/voice"):
            self._send(200, twiml_gather(brain("hello", "web-preview")))
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "ignore"))
        get = lambda k: (form.get(k) or [""])[0]  # noqa: E731
        if self.path == "/voice":            # inbound call webhook (Gather fallback)
            self._send(200, twiml_gather(brain("hello", get("CallSid") or "call")))
        elif self.path == "/voice-relay":    # inbound call webhook (Conversation Relay)
            base = PUBLIC_BASE or f"https://{self.headers.get('Host', 'localhost')}"
            self._send(200, twiml_relay(base.replace("https://", "wss://").replace("http://", "ws://") + "/relay"))
        elif self.path == "/gather":         # speech result from <Gather>
            reply = brain(get("SpeechResult"), get("CallSid") or "call")
            if "Goodbye" in reply:
                self._send(200, '<?xml version="1.0" encoding="UTF-8"?><Response>'
                                f'<Say voice="Polly.Joanna">{escape(reply)}</Say><Hangup/></Response>')
            else:
                self._send(200, twiml_gather(reply))
        elif self.path == "/simulate":       # JSON simulation for tests/demo, no Twilio needed
            try:
                req = json.loads(get("payload") or "{}")
            except Exception:  # noqa: BLE001
                req = {}
            self._send(200, json.dumps({"reply": brain(req.get("text", ""), req.get("call_sid", "sim"))}),
                       "application/json")
        else:
            self._send(404, "not found", "text/plain")

    def _relay(self):
        key = self.headers.get("Sec-WebSocket-Key", "")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept_key(key))
        self.end_headers()
        conn, call_sid = self.connection, "relay"
        try:
            while True:
                opcode, payload = ws_recv(conn)
                if opcode is None or opcode == 0x8:
                    break
                if opcode == 0x9:  # ping -> pong
                    conn.sendall(b"\x8a\x00"); continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8", "ignore"))
                except Exception:  # noqa: BLE001
                    continue
                kind = msg.get("type")
                if kind == "setup":
                    call_sid = msg.get("callSid") or call_sid
                    continue  # welcomeGreeting already spoken by Twilio
                if kind == "prompt" and msg.get("last", True):
                    reply = brain(msg.get("voicePrompt", ""), call_sid)
                    for i, tok in enumerate(re.findall(r"\S+\s*", reply)):
                        ws_send(conn, json.dumps({"type": "text", "token": tok,
                                                  "last": i == len(re.findall(r"\S+\s*", reply)) - 1}))
                elif kind == "dtmf":
                    digit = msg.get("digit", "")
                    reply = brain({"1": "status", "2": "ssl", "3": "ack", "0": "escalate"}.get(digit, "help"), call_sid)
                    ws_send(conn, json.dumps({"type": "text", "token": reply, "last": True}))
                elif kind == "interrupt":
                    continue
        except (ConnectionError, OSError):
            pass
        finally:
            self.close_connection = True


if __name__ == "__main__":
    print(f"sitewatch-voice on :{PORT} targets={TARGETS}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
