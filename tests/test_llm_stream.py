"""The streamed answer of the local text model against a stand-in server on 127.0.0.1 (no Ollama needed):
a normal answer, a model that never starts, and one that sends a token and then goes silent."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from _util import case, run
from freeflow import llm

MODE = {"kind": "ok"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"             # chunked, like Ollama: every token arrives as it is written

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if MODE["kind"] == "silent":
            time.sleep(6)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def chunk(text, done=False):
            data = (json.dumps({"message": {"content": text}, "done": done}) + "\n").encode()
            self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
            if done:
                self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        try:
            chunk("We can ")
            if MODE["kind"] == "stall":
                time.sleep(6)
                return
            chunk("meet on Friday.")
            chunk("", done=True)
        except OSError:
            pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % server.server_address[1]
TEXT = "we can meet on friday"


def ask(first=1.0):
    return llm.polish_with_ollama(TEXT, URL, "stand-in", timeout=10, first_token_timeout=first)


@case
def a_normal_answer_comes_back():
    MODE["kind"] = "ok"
    assert ask() == "We can meet on Friday."


@case
def a_model_that_never_starts_is_given_up_quickly():
    MODE["kind"] = "silent"
    t0 = time.time()
    try:
        ask()
        raise AssertionError("no exception")
    except llm.PolishSlow:
        pass
    assert time.time() - t0 < 2.5, time.time() - t0


@case
def a_model_that_stops_mid_answer_is_skipped_quietly():
    # was: a 3-4 s wait and a tray warning "Local model unreachable (ConnectionError)"
    MODE["kind"] = "stall"
    t0 = time.time()
    try:
        ask(first=5.0)                        # the wait for the first token is long; the stall limit is not
        raise AssertionError("no exception")
    except llm.PolishSlow as e:
        assert "middle" in str(e), e
    assert time.time() - t0 < llm.STALL_S + 1.0, time.time() - t0


if __name__ == "__main__":
    run()
