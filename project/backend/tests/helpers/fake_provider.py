"""A local HTTP server that answers like the Anthropic and OpenAI APIs.

It lets tests run the real SDKs, their retries and the OpenInference instrumentors without
calling a provider.
"""

import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.helpers.llm import sample_estimate

STREAM_REPLY = "Streamed text REPLY-MARKER?"
USAGE = {"input": 100, "cache_read": 30, "cache_write": 10, "output": 20}
# How long a "hang" request stays unanswered
HANG_SECONDS = 2.0
# How long a "stall" stream waits for the client to disconnect
STALL_SECONDS = 3.0
ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    429: "rate_limit_error",
    529: "overloaded_error",
}
# Stream failures that happen after the first piece of text
MID_STREAM_MODES = ("mid-drop", "mid-truncate", "mid-error", "mid-429", "stall")


class FakeProvider:
    def __init__(self):
        # Provider names whose requests fail with a 500
        self.failing: set[str] = set()
        # Fails this many requests with a 500, then succeeds
        self.fail_next = 0
        self.estimate_reply: str = sample_estimate().model_dump_json()
        self.stream_reply: str = STREAM_REPLY
        # Pause before the end of a stream, to leave time to disconnect
        self.stream_pause = 0.0
        # How requests are answered. "ok", an HTTP error status such as "429", or:
        # - drop: the connection closes with no response
        # - hang: no response for HANG_SECONDS
        # - not-json: a 200 with an HTML body
        # - cut-off: the reply reaches the output limit
        # - refusal: the model refuses
        # - filtered: OpenAI's content filter blocks the reply
        # - empty: a well-formed reply with no text
        # - mid-drop, mid-truncate: the stream ends early, abruptly or cleanly
        # - mid-error, mid-429: the stream sends an error event
        # - stall: the stream pauses and records whether the client disconnects
        self.mode = "ok"
        # Modes for the next requests, one each, before `mode` applies again
        self.next_modes: list[str] = []
        # False leaves the cache counts out, as when nothing was cached
        self.report_cache_usage = True
        # The message of HTTP errors. Real APIs can quote the request in it.
        self.error_message = "boom"
        # Extra headers sent with HTTP errors
        self.error_headers: dict[str, str] = {"retry-after-ms": "1"}
        # (path, headers with lowercase names, JSON body) of every request
        self.requests: list[tuple[str, dict[str, str], dict]] = []
        # Set by a "stall" stream when the client closes the connection
        self.disconnected = threading.Event()
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                provider._handle(self)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        # A short poll interval, so closing the server doesn't slow down every test
        threading.Thread(
            target=self._server.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def _handle(self, handler):
        length = int(handler.headers["content-length"])
        request = json.loads(handler.rfile.read(length))
        name = "openai" if "completions" in handler.path else "anthropic"
        headers = {key.lower(): value for key, value in handler.headers.items()}
        self.requests.append((handler.path, headers, request))
        mode = self.next_modes.pop(0) if self.next_modes else self.mode
        if name in self.failing or self.fail_next > 0:
            self.fail_next -= 1
            mode = "500"
        if mode.isdigit():
            kind = ERROR_TYPES.get(int(mode), "api_error")
            detail = {"type": kind, "message": self.error_message}
            error = {"type": "error", "error": detail}
            return _send(handler, int(mode), json.dumps(error), self.error_headers)
        if mode == "drop":
            return handler.connection.shutdown(socket.SHUT_RDWR)
        if mode == "hang":
            return time.sleep(HANG_SECONDS)
        if mode == "not-json":
            return _send(handler, 200, "<html>not json</html>")
        events = self._anthropic if name == "anthropic" else self._openai
        if not request.get("stream"):
            reply = events(request, False)
            _change_reply(name, reply, mode)
            return _send(handler, 200, json.dumps(reply))
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()
        self._send_stream(handler, name, events(request, True), mode)

    def _send_stream(self, handler, name, chunks, mode):
        # The number of events up to and including the first piece of text
        first_piece = 3 if name == "anthropic" else 1
        if mode == "empty":
            del chunks[first_piece - 1]
        if mode == "cut-off":
            chunks = _change_stop(name, chunks, "length", "max_tokens")
        if mode == "refusal":
            chunks = _change_stop(name, chunks, "content_filter", "refusal")
        try:
            for index, chunk in enumerate(chunks):
                if index == first_piece and mode in MID_STREAM_MODES:
                    return self._fail_stream(handler, name, mode)
                # Pause after the first piece of text has been sent
                if index == len(chunks) - 2:
                    time.sleep(self.stream_pause)
                handler.wfile.write(chunk.encode())
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _fail_stream(self, handler, name, mode):
        if mode == "mid-drop":
            handler.connection.shutdown(socket.SHUT_RDWR)
        elif mode in ("mid-error", "mid-429"):
            kind = "overloaded_error" if mode == "mid-error" else "rate_limit_error"
            error = {"type": "error", "error": {"type": kind, "message": "mid-boom"}}
            prefix = "event: error\n" if name == "anthropic" else ""
            handler.wfile.write(f"{prefix}data: {json.dumps(error)}\n\n".encode())
        elif mode == "stall":
            handler.wfile.flush()
            readable, _, _ = select.select([handler.connection], [], [], STALL_SECONDS)
            if readable and not handler.connection.recv(1, socket.MSG_PEEK):
                self.disconnected.set()

    def _anthropic(self, request, stream):
        usage = {
            "input_tokens": USAGE["input"],
            "output_tokens": USAGE["output"],
            "cache_read_input_tokens": USAGE["cache_read"],
            "cache_creation_input_tokens": USAGE["cache_write"],
        }
        if not self.report_cache_usage:
            del usage["cache_read_input_tokens"], usage["cache_creation_input_tokens"]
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
                {
                    "index": 0,
                    "delta": {"type": "text_delta", "text": self.stream_reply},
                },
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
        if not self.report_cache_usage:
            del usage["prompt_tokens_details"]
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
        delta = {"role": "assistant", "content": self.stream_reply}
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": usage},
        ]
        return [
            f"data: {json.dumps({**base, 'object': 'chat.completion.chunk', **c})}\n\n"
            for c in chunks
        ] + ["data: [DONE]\n\n"]


def _change_reply(name, reply, mode):
    """Turn a successful non-streamed reply into the one `mode` asks for."""
    if name == "anthropic":
        if mode == "cut-off":
            reply["stop_reason"] = "max_tokens"
            reply["content"][0]["text"] = '{"phases": ['
        elif mode == "refusal":
            reply["stop_reason"] = "refusal"
            reply["content"] = []
        elif mode == "empty":
            reply["content"] = []
        return
    choice = reply["choices"][0]
    if mode == "cut-off":
        choice["finish_reason"] = "length"
        choice["message"]["content"] = '{"phases": ['
    elif mode == "refusal":
        choice["message"] = {"role": "assistant", "content": None, "refusal": "No"}
    elif mode == "filtered":
        choice["finish_reason"] = "content_filter"
        choice["message"]["content"] = None
    elif mode == "empty":
        reply["choices"] = []


def _change_stop(name, chunks, openai_reason, anthropic_reason):
    old, new = (
        ('"end_turn"', f'"{anthropic_reason}"')
        if name == "anthropic"
        else ('"stop"', f'"{openai_reason}"')
    )
    return [chunk.replace(old, new) for chunk in chunks]


def _send(handler, status, body, headers=None):
    handler.send_response(status)
    handler.send_header("content-type", "application/json")
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body.encode())
