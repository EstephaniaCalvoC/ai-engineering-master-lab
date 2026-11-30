"""A local HTTP server that answers like the Anthropic and OpenAI APIs.

It lets tests run the real SDKs, their retries and the OpenInference instrumentors without
calling a provider.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.helpers.llm import sample_estimate

CHAT_REPLY = "STATUS: questions\nREPLY-MARKER?"
USAGE = {"input": 100, "cache_read": 30, "cache_write": 10, "output": 20}


class FakeProvider:
    def __init__(self):
        # Provider names whose requests fail with a 500
        self.failing: set[str] = set()
        # Fails this many requests with a 500, then succeeds
        self.fail_next = 0
        self.estimate_reply: str = sample_estimate().model_dump_json()
        self.chat_reply: str = CHAT_REPLY
        # Pause before the end of a stream, to leave time to disconnect
        self.stream_pause = 0.0
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                provider._handle(self)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def _handle(self, handler):
        length = int(handler.headers["content-length"])
        request = json.loads(handler.rfile.read(length))
        name = "openai" if "completions" in handler.path else "anthropic"
        if name in self.failing or self.fail_next > 0:
            self.fail_next -= 1
            error = {"type": "error", "error": {"type": "api_error", "message": "boom"}}
            return _send(handler, 500, json.dumps(error), {"retry-after-ms": "1"})
        events = self._anthropic if name == "anthropic" else self._openai
        if not request.get("stream"):
            return _send(handler, 200, json.dumps(events(request, False)))
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()
        chunks = events(request, True)
        try:
            for index, chunk in enumerate(chunks):
                # Pause after the first piece of text has been sent
                if index == len(chunks) - 2:
                    time.sleep(self.stream_pause)
                handler.wfile.write(chunk.encode())
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _anthropic(self, request, stream):
        usage = {
            "input_tokens": USAGE["input"],
            "output_tokens": USAGE["output"],
            "cache_read_input_tokens": USAGE["cache_read"],
            "cache_creation_input_tokens": USAGE["cache_write"],
        }
        message = {
            "id": "msg",
            "type": "message",
            "role": "assistant",
            "model": request["model"],
            "stop_reason": "end_turn",
            "stop_sequence": None,
        }
        if not stream:
            content = [{"type": "text", "text": self.estimate_reply}]
            return {**message, "content": content, "usage": usage}
        start = {**message, "content": [], "stop_reason": None, "usage": usage}
        events = [
            ("message_start", {"message": start}),
            (
                "content_block_start",
                {"index": 0, "content_block": {"type": "text", "text": ""}},
            ),
            (
                "content_block_delta",
                {"index": 0, "delta": {"type": "text_delta", "text": self.chat_reply}},
            ),
            ("content_block_stop", {"index": 0}),
            (
                "message_delta",
                {
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": USAGE["output"]},
                },
            ),
            ("message_stop", {}),
        ]
        return [
            f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n"
            for name, data in events
        ]

    def _openai(self, request, stream):
        usage = {
            # OpenAI's input count includes the cached tokens
            "prompt_tokens": USAGE["input"]
            + USAGE["cache_read"]
            + USAGE["cache_write"],
            "completion_tokens": USAGE["output"],
            "total_tokens": 160,
            "prompt_tokens_details": {
                "cached_tokens": USAGE["cache_read"],
                "cache_write_tokens": USAGE["cache_write"],
            },
        }
        base = {"id": "chat", "created": 0, "model": request["model"]}
        if not stream:
            message = {"role": "assistant", "content": self.estimate_reply}
            choice = {"index": 0, "finish_reason": "stop", "message": message}
            return {
                **base,
                "object": "chat.completion",
                "choices": [choice],
                "usage": usage,
            }
        delta = {"role": "assistant", "content": self.chat_reply}
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": usage},
        ]
        return [
            f"data: {json.dumps({**base, 'object': 'chat.completion.chunk', **c})}\n\n"
            for c in chunks
        ] + ["data: [DONE]\n\n"]


def _send(handler, status, body, headers=None):
    handler.send_response(status)
    handler.send_header("content-type", "application/json")
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body.encode())
