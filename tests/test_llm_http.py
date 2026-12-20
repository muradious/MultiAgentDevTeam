"""Real HTTP transport tests against a local OpenAI-compatible server (same protocol Ollama speaks).

These do not test model quality; they test that the client code path used on Colab works:
retries/backoff on 429, seed passthrough, timeouts, caching, metadata, and the whole CLI over HTTP.
"""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from devteam.llm import LLM
from devteam.mock import MockLLM

ROOT = Path(__file__).resolve().parent.parent
MSG = [{"role": "user", "content": "hi"}]


def start_server(script=None, delay=0.0, mock_backend=False):
    """script: list of (status, body) answered first, in order. Afterwards: echo, or the mock model."""
    state = {"requests": [], "script": list(script or [])}
    mock = MockLLM("flaky") if mock_backend else None

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, obj):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/api/version":
                return self._send(200, {"version": "0.0-test"})
            if self.path == "/api/tags":
                return self._send(200, {"models": [{"name": "qwen-test", "digest": "abc123",
                                                    "details": {"quantization_level": "Q4_K_M"}}]})
            self._send(404, {})

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append({"body": req, "auth": self.headers.get("Authorization")})
            time.sleep(delay)
            if state["script"]:
                status, body = state["script"].pop(0)
                return self._send(status, body)
            if req["messages"][-1]["content"].startswith("Reply with the single word OK"):   # evaluate.py preflight
                return self._send(200, {"choices": [{"message": {"content": "OK"}}], "usage": {}})
            if mock:
                text, usage = mock._request(req["messages"], req.get("temperature", 0))
            else:
                text, usage = "pong", {"prompt_tokens": 5, "completion_tokens": 2}
            self._send(200, {"choices": [{"message": {"content": text}}], "usage": usage})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1", state


def client(url, tmp_path, **kw):
    return LLM(base_url=url, model="qwen-test", cache_dir=tmp_path / "cache", backoff=0.01, **kw)


def test_retries_429_then_succeeds_and_sends_seed_and_key(tmp_path):
    srv, url, st = start_server(script=[(429, {"error": "slow down"}), (503, {})])
    llm = client(url, tmp_path, api_key="k", seed=1234)
    assert llm.chat(MSG) == "pong"
    assert len(st["requests"]) == 3                      # 429, 503, then success
    last = st["requests"][-1]
    assert last["body"]["seed"] == 1234 and last["auth"] == "Bearer k"
    assert llm.usage.prompt_tokens == 5 and llm.usage.completion_tokens == 2
    srv.shutdown()


def test_cache_hit_and_seed_is_part_of_cache_key(tmp_path):
    srv, url, st = start_server()
    a = client(url, tmp_path, seed=1)
    a.chat(MSG)
    a.chat(MSG)                                          # identical call: served from disk
    assert len(st["requests"]) == 1 and a.usage.calls == 2 and a.usage.network_calls == 1
    client(url, tmp_path, seed=2).chat(MSG)               # other seed must NOT reuse the cache
    assert len(st["requests"]) == 2
    srv.shutdown()


def test_seed_not_sent_when_disabled_but_still_separates_cache(tmp_path):
    srv, url, st = start_server()
    client(url, tmp_path, seed=1, send_seed=False).chat(MSG)
    client(url, tmp_path, seed=2, send_seed=False).chat(MSG)   # different repeat: must hit the server again
    assert len(st["requests"]) == 2 and all("seed" not in q["body"] for q in st["requests"])
    srv.shutdown()


def test_client_error_is_not_retried(tmp_path):
    srv, url, st = start_server(script=[(400, {"error": "bad"})])
    with pytest.raises(RuntimeError, match="400"):
        client(url, tmp_path).chat(MSG)
    assert len(st["requests"]) == 1
    srv.shutdown()


def test_timeout_raises_after_retries(tmp_path):
    srv, url, st = start_server(delay=1.0)
    llm = client(url, tmp_path, timeout=0.2, retries=2)
    with pytest.raises(RuntimeError, match="failed after 2 attempts"):
        llm.chat(MSG)
    srv.shutdown()


def test_full_cli_over_http_with_ollama_provider(tmp_path):
    """evaluate.py --provider ollama against a local server: transport + metadata + scoring end to end."""
    srv, url, st = start_server(mock_backend=True)
    out = tmp_path / "res"
    r = subprocess.run([sys.executable, str(ROOT / "evaluate.py"), "--provider", "ollama", "--model", "qwen-test",
                        "--base-url", url, "--mode", "team", "--spec", "todo", "--seeds", "1",
                        "--out", str(out), "--cache", str(tmp_path / "c"), "--backoff", "0.01"],
                       capture_output=True, text=True, cwd=ROOT)
    assert "13/13" in r.stdout, r.stdout + r.stderr
    row = json.loads((out / "results.jsonl").read_text().splitlines()[0])
    assert row["model"] == "qwen-test" and row["usage"]["network_calls"] > 0
    meta = json.loads((out / "meta.json").read_text())[0]
    assert meta["ollama_version"] == "0.0-test" and meta["model_digest"] == "abc123"
    runs = [q for q in st["requests"] if not q["body"]["messages"][-1]["content"].startswith("Reply with the single word OK")]
    assert all("seed" in q["body"] and q["body"]["seed"] == 1000 for q in runs)
    srv.shutdown()


def test_cli_stops_before_running_when_the_model_endpoint_is_rejected(tmp_path):
    """Regression (Gemini run): a retired model name returned HTTP 404 and 18 empty runs were saved as finished."""
    srv, url, st = start_server(script=[(404, {"error": "model no longer available"})] * 3)
    out = tmp_path / "res"
    r = subprocess.run([sys.executable, str(ROOT / "evaluate.py"), "--provider", "ollama", "--model", "gone",
                        "--base-url", url, "--mode", "single", "--spec", "todo", "--seeds", "1",
                        "--out", str(out), "--cache", str(tmp_path / "c"), "--backoff", "0.01"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode != 0 and "PREFLIGHT FAILED" in r.stderr
    assert not (out / "results.jsonl").exists()
    srv.shutdown()


def test_quota_errors_mid_run_are_not_saved_as_results(tmp_path):
    """Regression (Gemini 429): runs that died on the API were stored as finished with a 0 score, so a re-run skipped them."""
    ok = (200, {"choices": [{"message": {"content": "OK"}}], "usage": {}})
    srv, url, st = start_server(script=[ok] + [(429, {"error": "quota"})] * 30)
    out = tmp_path / "res"
    r = subprocess.run([sys.executable, str(ROOT / "evaluate.py"), "--provider", "ollama", "--model", "m",
                        "--base-url", url, "--mode", "single", "--spec", "todo", "--seeds", "1",
                        "--out", str(out), "--cache", str(tmp_path / "c"), "--backoff", "0.01"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode != 0 and "STOPPED" in r.stderr
    assert not (out / "results.jsonl").exists() or (out / "results.jsonl").read_text() == ""
    srv.shutdown()


def test_min_interval_spaces_requests(tmp_path):
    srv, url, st = start_server()
    llm = client(url, tmp_path, min_interval=0.3)
    t = time.time()
    llm.chat([{"role": "user", "content": "a"}])
    llm.chat([{"role": "user", "content": "b"}])
    assert time.time() - t >= 0.3
    srv.shutdown()


def test_request_cap_stops_cleanly_and_resume_uses_the_cache(tmp_path):
    """Free tier with N requests/day: stop at the cap without saving a half run; the next invocation replays cached replies."""
    srv, url, st = start_server(mock_backend=True)
    out = tmp_path / "res"
    base = [sys.executable, str(ROOT / "evaluate.py"), "--provider", "ollama", "--model", "qwen-test", "--base-url", url,
            "--mode", "single_review", "--spec", "todo", "--seeds", "1", "--out", str(out), "--cache", str(tmp_path / "c"), "--backoff", "0.01"]
    r1 = subprocess.run(base + ["--max-requests", "2"], capture_output=True, text=True, cwd=ROOT)
    assert r1.returncode != 0 and "REQUEST CAP" in r1.stderr
    n1 = len(st["requests"])
    assert n1 == 2                                         # preflight + one real call, then stopped
    assert not (out / "results.jsonl").exists() or (out / "results.jsonl").read_text() == ""
    r2 = subprocess.run(base, capture_output=True, text=True, cwd=ROOT)   # "next day": no cap
    assert "done" in r2.stdout and (out / "results.jsonl").read_text().strip()
    srv.shutdown()
