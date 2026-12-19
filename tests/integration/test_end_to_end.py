"""End-to-end: the router in front of two mock backends.

Red/green without a cluster: start the router against a temp routes.yaml
pointing at in-process mock backends, send one prompt per tier, and assert
the backend that answered matches the label the router claims.
"""

import importlib.util
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    mock = load("mock_backend", SRC / "mock_backend.py")
    router = load("router_e2e", SRC / "router.py")

    # two backends on ephemeral ports
    backends = {}
    for name in ("small", "general"):
        server = mock.ThreadingHTTPServer(("127.0.0.1", 0), mock.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        backends[name] = (server, port)

    small_port = backends["small"][1]
    general_port = backends["general"][1]

    # a minimal policy: SIMPLE -> small, everything else -> general
    config = tmp_path_factory.mktemp("config") / "routes.yaml"
    config.write_text(
        "default:\n"
        "  model: general-model\n"
        "  base_url_env: GENERAL_BASE_URL\n"
        f"labels:\n"
        "  SIMPLE:\n"
        "    model: small-model\n"
        "    base_url_env: SMALL_BASE_URL\n"
    )
    os.environ.update(
        SMALL_BASE_URL=f"http://127.0.0.1:{small_port}",
        GENERAL_BASE_URL=f"http://127.0.0.1:{general_port}",
        ROUTER_CONFIG=str(config),
    )
    router.LABELS, router.DEFAULT = router.load_config(str(config))

    server = router.Server(("127.0.0.1", 0), router.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    yield router, port

    server.shutdown()
    for server, _ in backends.values():
        server.shutdown()


def post(port, payload):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        body = json.loads(response.read())
        return response.status, body, response.headers


def wait_ready(port, attempts=50):
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("router never became ready")


CASES = [
    ("What is the capital of Portugal?", "SIMPLE", "small-model"),
    ("Design a fault-tolerant queue in Go.", "COMPLEX", "general-model"),
    ("Fix the failing unit test in the auth module.", "CODE", "general-model"),
]


def test_routes_by_label_and_rewrites_model(stack):
    router_module, port = stack
    wait_ready(port)
    for prompt, expected_label, expected_model in CASES:
        status, body, headers = post(
            port,
            {
                "model": "client-sent-name",  # deliberately not a real model
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 8,
            },
        )
        assert status == 200
        assert headers["X-Router-Label"] == expected_label
        assert headers["X-Router-Model"] == expected_model
        assert body["model"] == expected_model  # the backend saw the rewrite


def test_healthz_reports_labels(stack):
    router_module, port = stack
    wait_ready(port)
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as response:
        body = json.loads(response.read())
    assert body["status"] == "ok"
    assert "SIMPLE" in body["labels"]


def test_metrics_counts_routed_tokens(stack):
    router_module, port = stack
    wait_ready(port)
    before = 3  # cases already sent by test_routes_by_label_and_rewrites_model
    status, body, headers = post(
        port,
        {
            "model": "client-sent-name",
            "messages": [{"role": "user", "content": "What is the capital of France?"}],
            "max_tokens": 8,
        },
    )
    assert status == 200
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as response:
        metrics = response.read().decode()
    # the mock reports usage.prompt_tokens=7 per request; at least one request
    # must be counted for the SIMPLE lane, and token counters must be nonzero
    assert 'label="SIMPLE",model="small-model"' in metrics
    assert "semantic_router_tokens_prompt_total 0" not in metrics
    assert "semantic_router_request_duration_seconds_count" in metrics
