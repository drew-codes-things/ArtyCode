import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_KEY = "mk_messages_0123456789"
MODEL = "stand-in-model"
SMALL_MODEL = "stand-in-small"


def support(on: bool = True) -> dict:
    return {"supported": on}


def sent_key(entry: dict) -> str:
    return entry["headers"].get("x-api-key") or entry["headers"].get("Authorization", "").removeprefix("Bearer ")


def model_info(name: str, window=200_000, output=128_000, adaptive=True, effort=True) -> dict:
    levels = {level: support(effort) for level in ("low", "medium", "high", "xhigh", "max")}
    types = {kind: support(kind == "adaptive" and adaptive) for kind in ("adaptive", "enabled", "disabled",
                                                                          "between_tools")}
    return {"id": name, "type": "model", "display_name": name, "created_at": "2026-01-01T00:00:00Z",
            "lifecycle": "active", "max_input_tokens": window, "max_tokens": output,
            "capabilities": {"thinking": {"supported": adaptive, "types": types},
                             "effort": {"supported": effort, **levels}}}


class MessagesServer:
    def __init__(self, models=None, posts=None, key=GOOD_KEY, x_key_only=False, listing_delay=0.0):
        self.listing_delay = listing_delay
        self.x_key_only = x_key_only
        self.models = {MODEL: model_info(MODEL)} if models is None else models
        self.posts = list(posts or [])
        self.key = key
        self.requests: list[dict] = []


def sse(events: list[dict]) -> str:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)


def block_events(index: int, block: dict) -> list[dict]:
    if block["type"] == "text":
        return [{"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": block["text"]}}]
    if block["type"] == "thinking":
        return [{"type": "content_block_start", "index": index,
                 "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
                {"type": "content_block_delta", "index": index,
                 "delta": {"type": "thinking_delta", "thinking": block["thinking"]}},
                {"type": "content_block_delta", "index": index,
                 "delta": {"type": "signature_delta", "signature": block.get("signature", "sig")}}]
    return [{"type": "content_block_start", "index": index,
             "content_block": {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}},
            {"type": "content_block_delta", "index": index,
             "delta": {"type": "input_json_delta", "partial_json": block["partial_json"]}}]


def message_stream(blocks: list[dict], stop_reason: str = "end_turn", input_tokens: int = 10) -> str:
    events = [{"type": "message_start", "message": {
        "id": "msg_stand_in", "type": "message", "role": "assistant", "model": MODEL, "content": [],
        "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": 1, "cache_read_input_tokens": 4}}}]
    for index, block in enumerate(blocks):
        events += block_events(index, block) + [{"type": "content_block_stop", "index": index}]
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 20}}, {"type": "message_stop"}]
    return sse(events)


def error_body(kind: str, message: str) -> str:
    return json.dumps({"type": "error", "error": {"type": kind, "message": message}})


def handler_for(server: MessagesServer):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status: int, data: str, content_type: str = "application/json"):
            raw = data.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def record(self, body):
            server.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                    "body": body})

        def refused(self) -> bool:
            bearer = (self.headers.get("Authorization") or "")[7:]
            if server.key == self.headers.get("x-api-key") or (server.key == bearer and not server.x_key_only):
                return False
            self.send(401, error_body("authentication_error", "invalid key"))
            return True

        def do_GET(self):
            self.record(None)
            time.sleep(server.listing_delay)
            if self.refused():
                return
            name = self.path.split("?")[0].removeprefix("/v1/models").strip("/")
            if not name:
                listed = list(server.models.values())
                self.send(200, json.dumps({"data": listed, "has_more": False, "first_id": None, "last_id": None}))
            elif name in server.models:
                self.send(200, json.dumps(server.models[name]))
            else:
                self.send(404, error_body("not_found_error", f"model: {name}"))

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            self.record(body)
            if self.refused():
                return
            if not server.posts:
                self.send(500, error_body("api_error", "nothing scripted"))
                return
            status, data = server.posts.pop(0) if len(server.posts) > 1 else server.posts[0]
            self.send(status, data, "text/event-stream" if status == 200 else "application/json")

    return Handler


@contextmanager
def messages_server(**options):
    state = MessagesServer(**options)
    http = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(state))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{http.server_address[1]}", state
    finally:
        http.shutdown()
        http.server_close()
