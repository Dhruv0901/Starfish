"""Shared by the routing tests: the real live handler on a loopback port with a counting fake Claude."""

import _socket
import json
import socket
import threading
import time
from http.client import HTTPConnection

from shopping_assistant.provider import ProviderResult
from shopping_assistant.server import BoundedThreadingHTTPServer, make_handler

CODE = "tester-code"
PICNIC = [
    {"name": "Obela Classic Hommus", "description": "Smooth chickpea dip in a tub.", "reason": "Easy to pack."},
    {"name": "Arnott's Vita-Weat Crackers", "description": "Crisp wholegrain crackers.", "reason": "Good with dip."},
]


class FakeClaude:
    """Counts calls and answers with `products`, however many were asked for. Can fail like the real adapter."""
    model_id, max_tokens, timeout = "fake-model", 2048, 30

    def __init__(self, products=PICNIC, error=None, stop_reason="end_turn", text=None):
        self.products, self.error, self.stop_reason, self.text = products, error, stop_reason, text
        self.payloads = []

    @property
    def calls(self):
        return len(self.payloads)

    def generate(self, system_prompt, user_payload, output_schema):
        self.payloads.append(json.loads(user_payload)["request"])
        if self.error:
            raise self.error
        top_n = self.payloads[-1]["top_n"]
        products = self.products[:top_n]
        text = self.text or json.dumps({
            "interpreted_description": "What the shopper asked for.", "assumptions": [], "products": products,
            "shortfall_reason": None if len(products) == top_n else "Few products fit."})
        return ProviderResult(text=text, stop_reason=self.stop_reason, provider_request_id="req_fake",
                              model_id="fake-model", input_tokens=10, output_tokens=20)


def allow_loopback(monkeypatch):
    def connect(sock, address):  # conftest blocks every connect; allow just this server
        assert address[0] == "127.0.0.1"
        return _socket.socket.connect(sock, address)
    monkeypatch.setattr(socket.socket, "connect", connect)


class LiveServer:
    def __init__(self, provider, router, trace_path, port=0, **options):
        self.provider, self.router, self.trace_path = provider, router, trace_path
        self.server = BoundedThreadingHTTPServer(("127.0.0.1", port), make_handler(
            provider, "live", trace_path=trace_path, tester_code=CODE, router=router, **options))
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def send(self, body: bytes, code=CODE, method="POST", path="/recommendations", headers=()):
        conn = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        conn.putrequest(method, path)
        for name, value in [("Content-Length", str(len(body or b""))), *([("X-Starfish-Tester-Code", code)] if code else []), *headers]:
            conn.putheader(name, value)
        conn.endheaders(body)
        response = conn.getresponse()
        result = response.status, json.loads(response.read())
        conn.close()
        return result

    def ask(self, prompt, top_n=6, headers=()):
        return self.ask_body(json.dumps({"prompt": prompt, "top_n": top_n}).encode(), headers)

    def ask_body(self, body, headers=()):
        """One search: (status, envelope, its trace record). Asserts that it wrote exactly one record."""
        before = len(self.traces())
        status, envelope = self.send(body, headers=headers)
        records = self.wait_for_traces(before + 1)
        assert len(records) == before + 1 and records[-1]["request_id"] == envelope["request_id"]
        return status, envelope, records[-1]

    def traces(self):
        if not self.trace_path.exists():
            return []
        # The HTTP response can arrive mid-append. Only a newline commits a
        # complete JSONL record. Malformed complete records still fail loudly.
        complete, _, _ = self.trace_path.read_text(encoding="utf-8").rpartition("\n")
        return [json.loads(line) for line in complete.splitlines()]

    def wait_for_traces(self, count, *, request_ids=None):
        """The handler writes after responding. Only count the requested batch when other requests overlap."""
        deadline = time.monotonic() + 5
        while True:
            records = self.traces()
            if request_ids is not None:
                records = [r for r in records if r["request_id"] in request_ids]
            if len(records) >= count or time.monotonic() >= deadline:
                return records
            time.sleep(0.005)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        if self.router:
            self.router.close()


def names(envelope):
    return [p["name"] for p in envelope["data"]["products"]]
