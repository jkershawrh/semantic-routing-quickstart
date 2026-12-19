"""Unit tests for the router's decision logic.

The CODE detection table and the prose-is-not-code table are the 19-case
corpus measured on the source lab (2026-12-17/18) and pinned here so the
generalization cannot silently drift from the pattern it came from.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest
import yaml

SRC = Path(__file__).resolve().parents[2] / "src"


def load_router():
    spec = importlib.util.spec_from_file_location("router", SRC / "router.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["router"] = module
    spec.loader.exec_module(module)
    return module


router = load_router()


def body(text):
    return {"model": "client-sent-name", "messages": [{"role": "user", "content": text}]}


def image_body(text="What color is this?"):
    return {
        "model": "client-sent-name",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }],
    }


# --- VISION -----------------------------------------------------------------

def test_image_part_routes_vision():
    assert router.decide(image_body())[0] == "VISION"


def test_vision_beats_empty_text():
    # A vision request may carry an image and no text at all.
    empty = image_body("")
    empty["messages"][0]["content"] = [{"type": "image_url", "image_url": {"url": "x"}}]
    assert router.decide(empty)[0] == "VISION"


def test_code_does_not_beat_vision():
    codey = image_body("```python\ndef f():\n    pass\n```")
    assert router.decide(codey)[0] == "VISION"


# --- CODE: the measured 19-case corpus ---------------------------------------

CODE_PROMPTS = [
    "Write a Python function that retries an HTTP call with backoff.",
    "fix the failing unit test in the auth module",
    "Implement a rate limiter class in Rust.",
    "Write a regex that matches ISO dates.",
    "SELECT id, name FROM users WHERE active = 1;",
    "The build fails at auth/handler.go:88",
    "Here is my code:\n```python\nprint('hi')\n```",
    "Debug this: Traceback (most recent call last)\n  File \"x.py\", line 1",
    "import os\nimport sys",
    "def calculate_total(items):",
    "async def fetch_all(urls):",
    "Segmentation fault at startup",
    "TypeError: 'NoneType' object is not subscriptable",
    "panic: runtime error: invalid memory address",
    "Refactor this SELECT id FROM users WHERE active = 1 query.",
    "Generate a SQL query for monthly revenue.",
    "Port this script to a Go module.",
    "Optimize the endpoint handler.",
    "undefined is not a function",
]

PROSE_PROMPTS = [
    "Summarize this document in three bullets.",
    "Draft an email to the vendor.",
    "Design a fault-tolerant queue in Go.",  # design question, not a code request
    "Explain the difference between a mutex and a semaphore.",
    "What is 2+2?",
    "Prove by induction that the sum of 1 to n is n(n+1)/2.",
    "What did the class of 2019 do?",
    "Write a short paragraph about the tide tables.",
    "Compare the two vendors and recommend one.",
    "Fix the summary so it is under 100 words.",  # the trap: "fix" + non-code artefact
    "Read a CSV file and return the total of one column.",  # instruction without artefact word
    "What is the capital of Portugal?",
]


@pytest.mark.parametrize("prompt", CODE_PROMPTS)
def test_code_detection_table(prompt):
    assert router.looks_like_code(prompt) is not None
    assert router.decide(body(prompt))[0] == "CODE"


@pytest.mark.parametrize("prompt", PROSE_PROMPTS)
def test_prose_is_not_code(prompt):
    assert router.looks_like_code(prompt) is None


# --- length gates -------------------------------------------------------------

def make_long(n_chars):
    return "Please summarize. " + "a" * n_chars


def test_long_threshold(monkeypatch):
    monkeypatch.setattr(router, "heuristic_label", lambda t: "SIMPLE")
    assert router.decide(body(make_long(4 * 3500 + 100)))[0] == "LONG"


def test_xlong_threshold(monkeypatch):
    monkeypatch.setattr(router, "heuristic_label", lambda t: "SIMPLE")
    assert router.decide(body(make_long(4 * 7000 + 100)))[0] == "XLONG"


def test_length_does_not_override_complex():
    # Length does not make a prompt complex; MEDIUM/COMPLEX/REASONING keep
    # their route regardless of size.
    router_mod = router
    original = router_mod.heuristic_label
    try:
        router_mod.heuristic_label = lambda t: "COMPLEX"
        assert router_mod.decide(body(make_long(4 * 7000 + 100)))[0] == "COMPLEX"
    finally:
        router_mod.heuristic_label = original


def test_short_prompt_stays_simple(monkeypatch):
    monkeypatch.setattr(router, "heuristic_label", lambda t: "SIMPLE")
    assert router.decide(body("hello"))[0] == "SIMPLE"


# --- prompt extraction ---------------------------------------------------------

def test_last_user_message_wins():
    multi = {"messages": [
        {"role": "system", "content": "be helpful"},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "an answer"},
        {"role": "user", "content": "second question"},
    ]}
    assert router.prompt_text(multi) == "second question"


def test_multipart_text_is_joined():
    multipart = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "hello"}, {"type": "text", "text": "world"},
    ]}]}
    assert router.prompt_text(multipart) == "hello world"


def test_empty_body_is_unknown():
    assert router.decide({})[0] == "UNKNOWN"


# --- routing map ---------------------------------------------------------------

def test_target_for_known_label():
    with open(SRC / "routes.yaml") as handle:
        config = yaml.safe_load(handle)
    labels, default = config["labels"], config["default"]
    assert router.target_for("REASONING", labels, default)["model"] == "thinking-model"


def test_unknown_label_falls_back_to_default():
    with open(SRC / "routes.yaml") as handle:
        config = yaml.safe_load(handle)
    labels, default = config["labels"], config["default"]
    assert router.target_for("SOMETHING_ELSE", labels, default) is default


def test_config_names_env_vars_not_urls():
    # The invariant this whole pattern exists for: no backend URL, no
    # credential, and no provider name in the policy file.
    raw = (SRC / "routes.yaml").read_text()
    assert "http://" not in raw and "https://" not in raw
    assert "sk-" not in raw


# --- forwarding ----------------------------------------------------------------

def test_forward_rewrites_model_and_adds_credential(monkeypatch):
    captured = {}

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "application/json"}
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def read(self):
            return b'{"ok": true}'

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["headers"] = request.headers
        captured["data"] = json.loads(request.data)
        return FakeResponse()

    monkeypatch.setattr(router.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("SMALL_BASE_URL", "http://backend.example:8000/")
    monkeypatch.setenv("SMALL_API_KEY", "test-key-123")
    target = {"model": "small-model", "base_url_env": "SMALL_BASE_URL", "api_key_env": "SMALL_API_KEY"}
    status, _, response = router.forward(
        target,
        {"model": "client-sent-name", "messages": [{"role": "user", "content": "hi"}]},
        "/v1/chat/completions",
    )
    assert status == 200
    assert captured["url"] == "http://backend.example:8000/v1/chat/completions"
    assert captured["data"]["model"] == "small-model"
    assert captured["headers"]["Authorization"] == "Bearer test-key-123"


def test_forward_without_configured_backend_raises(monkeypatch):
    monkeypatch.delenv("MISSING_BASE_URL", raising=False)
    with pytest.raises(ValueError):
        router.forward({"model": "m", "base_url_env": "MISSING_BASE_URL"}, {}, "/x")


def test_forward_with_malformed_target_raises():
    with pytest.raises(ValueError):
        router.forward({"model": "m"}, {}, "/x")


# --- metrics --------------------------------------------------------------------

def test_usage_of_extracts_tokens():
    body = json.dumps({"usage": {"prompt_tokens": 12, "completion_tokens": 4}}).encode()
    assert router.usage_of(body) == (12, 4)


def test_usage_of_tolerates_missing_or_garbage():
    assert router.usage_of(b"{}") == (0, 0)
    assert router.usage_of(b"not json") == (0, 0)
    assert router.usage_of(json.dumps({"usage": None}).encode()) == (0, 0)


def test_record_and_render_metrics():
    router._METRICS.update(
        {"requests": {}, "tokens_prompt": 0, "tokens_completion": 0,
         "errors": 0, "duration_count": 0, "duration_sum": 0.0}
    )
    router.record_request("SIMPLE", "small-model", 0.25, 10, 5)
    router.record_request("SIMPLE", "small-model", 0.5, 1, 1, error=True)
    text = router.render_metrics()
    assert 'label="SIMPLE",model="small-model"} 2' in text
    assert "semantic_router_tokens_prompt_total 11" in text
    assert "semantic_router_tokens_completion_total 6" in text
    assert "semantic_router_errors_total 1" in text
    assert "semantic_router_request_duration_seconds_count 2" in text


def test_metrics_render_is_thread_safe():
    import threading
    router._METRICS.update(
        {"requests": {}, "tokens_prompt": 0, "tokens_completion": 0,
         "errors": 0, "duration_count": 0, "duration_sum": 0.0}
    )
    def hammer():
        for _ in range(200):
            router.record_request("SIMPLE", "small-model", 0.001, 1, 1)
    threads = [threading.Thread(target=hammer) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert "semantic_router_tokens_prompt_total 1600" in router.render_metrics()


def test_heuristic_covers_the_four_semantic_labels():
    assert router.heuristic_label("What is 2+2?") == "SIMPLE"
    assert router.heuristic_label("Prove by induction that sum 1..n = n(n+1)/2.") == "REASONING"
    assert "COMPLEX" == router.heuristic_label("Design a microservices architecture for a store.")
