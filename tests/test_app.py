"""Simulated Twilio payloads: Gather webhooks + Conversation Relay WS frames."""
import json, os, socket, struct, subprocess, sys, time, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18091
BASE = f"http://127.0.0.1:{PORT}"


def post(path, form):
    req = urllib.request.Request(BASE + path, data=urllib.parse.urlencode(form).encode())
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.read().decode()


def ws_client():
    s = socket.create_connection(("127.0.0.1", PORT), timeout=10)
    s.sendall((f"GET /relay HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n").encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        resp += s.recv(4096)
    assert b"101" in resp.split(b"\r\n")[0], resp[:200]
    return s


def ws_send(s, text):
    data, mask = text.encode(), b"\x01\x02\x03\x04"
    head = bytearray([0x81, 0x80 | len(data)]) if len(data) < 126 else bytearray([0x81, 0xFE]) + struct.pack(">H", len(data))
    s.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def ws_recv(s):
    def read(n):
        buf = b""
        while len(buf) < n:
            buf += s.recv(n - len(buf))
        return buf
    b1, b2 = read(2)
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", read(2))[0]
    return read(ln).decode()


def main():
    env = {**os.environ, "PORT": str(PORT), "WATCH_TARGETS": "https://example.com/"}
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                with urllib.request.urlopen(BASE + "/health", timeout=2) as r:
                    assert json.load(r)["ok"]
                break
            except Exception:
                time.sleep(0.2)
        # 1. inbound call -> Gather TwiML greeting
        code, body = post("/voice", {"CallSid": "CA-sim-1", "From": "+10000000000"})
        assert code == 200 and "<Gather" in body and "SiteWatch" in body, body
        # 2. speech result -> status answer with live check
        code, body = post("/gather", {"CallSid": "CA-sim-1", "SpeechResult": "are my sites up?"})
        assert "example.com is up" in body, body
        # 3. SSL intent
        _, body = post("/gather", {"CallSid": "CA-sim-1", "SpeechResult": "when does the SSL certificate expire?"})
        assert "days left" in body, body
        # 4. ack + escalate state
        _, body = post("/gather", {"CallSid": "CA-sim-1", "SpeechResult": "ack"})
        assert "Acknowledged" in body, body
        _, body = post("/gather", {"CallSid": "CA-sim-1", "SpeechResult": "escalate please"})
        assert "Escalated" in body, body
        # 5. goodbye hangs up
        _, body = post("/gather", {"CallSid": "CA-sim-1", "SpeechResult": "goodbye"})
        assert "<Hangup/>" in body, body
        # 6. Conversation Relay TwiML
        _, body = post("/voice-relay", {"CallSid": "CA-sim-2"})
        assert "ConversationRelay" in body and "wss://" in body, body
        # 7. Relay WebSocket: setup + prompt -> streamed text tokens, last=true
        s = ws_client()
        ws_send(s, json.dumps({"type": "setup", "callSid": "CA-sim-2", "from": "+1", "to": "+2"}))
        ws_send(s, json.dumps({"type": "prompt", "voicePrompt": "site status", "last": True}))
        tokens, last = "", False
        while not last:
            msg = json.loads(ws_recv(s))
            assert msg["type"] == "text"
            tokens += msg["token"]; last = msg["last"]
        assert "example.com is up" in tokens, tokens
        # 8. DTMF 1 -> status
        ws_send(s, json.dumps({"type": "dtmf", "digit": "1"}))
        assert "example.com" in json.loads(ws_recv(s))["token"]
        s.close()
        # 9. status.json
        with urllib.request.urlopen(BASE + "/status.json", timeout=15) as r:
            data = json.load(r)
        assert data["sites"][0]["ok"] and data["sites"][0]["ssl_days"] > 0, data
        print("ALL 9 SIMULATED-CALL TESTS PASS")
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
