"""Semantic request routing for OpenAI-compatible chat completions.

One endpoint in front of many OpenAI-compatible model backends. Each request
is labelled — structurally where structure decides (an image, code shape,
prompt length), semantically otherwise — and the label selects the backend
that answers. The client always calls the router and never picks the model.

This is the generalization of a pattern proven on a single-node OpenShift lab
with seven models (see the evidence trail in the source lab's
`spike/semantic-routing/`): four of the nine labels are decided without any
classifier at all, because the measured failure of a semantic answer for those
four is structural, not tunable:

  VISION  the request carries an image part. A text classifier cannot see it.
  CODE    the prompt contains code structure (fenced blocks, declarations,
          imports, tracebacks, SQL, file:line, runtime errors, or a narrow
          verb-of-making + artefact shape). A learned CODE taxonomy measured
          a 0.030 median margin against ~1.0 for complexity, and labelled
          "summarize this document" as CODE.
  LONG /  a SIMPLE-or-unclassified prompt past ~3,500 / ~7,000 estimated
  XLONG   tokens. Decided after classification, because length does not make
          a prompt complex — it only disqualifies small context windows.

Everything else is the classifier's call: SIMPLE, MEDIUM, COMPLEX, REASONING.

The classifier is pluggable. `heuristic` (default) is a local, dependency-free
complexity heuristic so the quickstart runs anywhere; `http` defers to any
service that answers `{"label": ..., "score": ...}` (for example an llm-d-sc
gRPC-to-HTTP shim). When the classifier is unavailable, the router degrades
to the default route and stays transparent — a routing hint is never worth
failing a request over.

Labels map to backends through `routes.yaml`; the mapping, not the client,
decides which model serves. The caller-supplied `model` field is ignored and
overwritten, and the answer is stamped with `X-Router-Label` and
`X-Router-Model` so the decision is observable.
"""

import json
import logging
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

LISTEN = os.environ.get("ROUTER_LISTEN", "0.0.0.0:8080")
CONFIG_PATH = os.environ.get("ROUTER_CONFIG", "/etc/semantic-router/routes.yaml")
CLASSIFIER = os.environ.get("ROUTER_CLASSIFIER", "heuristic")
CLASSIFIER_URL = os.environ.get("ROUTER_CLASSIFIER_URL", "")
CLASSIFIER_TIMEOUT = float(os.environ.get("ROUTER_CLASSIFIER_TIMEOUT", "2"))
LONG_PROMPT_TOKENS = int(os.environ.get("ROUTER_LONG_PROMPT_TOKENS", "3500"))
WIDE_PROMPT_TOKENS = int(os.environ.get("ROUTER_WIDE_PROMPT_TOKENS", "7000"))
NARROW_CONTEXT_LABELS = ("SIMPLE", "UNKNOWN")

IMAGE_PART_TYPES = ("image_url", "input_image", "image")

# Code structure, not code vocabulary. An anchored word list was measured and
# rejected: "summarize this document in three bullets" scored as CODE. These
# match things only a code request carries.
CODE_PATTERNS = (
    ("fenced block", re.compile(r"```")),
    (
        "declaration",
        re.compile(r"(?m)^\s*(?:async\s+)?(?:def|class|func|function)\s+[A-Za-z_]\w*\s*[(:]"),
    ),
    ("import", re.compile(r"(?m)^\s*(?:import|from|package|using|#include)\s+\S")),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
    ("sql", re.compile(r"(?mi)^\s*SELECT\s+.+\bFROM\b")),
    (
        "file:line",
        re.compile(r"\b[\w./-]+\.(?:py|go|rs|js|ts|tsx|java|c|cc|cpp|h|rb|sh|ya?ml|json):\d+"),
    ),
    (
        "runtime error",
        re.compile(
            r"\b(?:Segmentation fault|NullPointerException|undefined is not a function|"
            r"panic: |IndexError|TypeError: )"
        ),
    ),
    # A *request for* code in prose carries no code structure, so it needs its
    # own rule, kept narrow: a verb that asks for an artefact, within one
    # clause of that artefact. "design a fault-tolerant queue in Go" is a
    # design question and must not match; "fix the failing unit test" is code.
    (
        "code request",
        re.compile(
            r"(?i)\b(?:write|implement|refactor|debug|fix|optimi[sz]e|port|generate)\b"
            r"[^.\n]{0,60}?\b(?:function|class|method|module|script|program|"
            r"regular expression|regex|sql|query|unit test|test suite|test case|"
            r"handler|endpoint)\b"
        ),
    ),
)

# --- heuristic classifier ---------------------------------------------------
# A deliberately unambitious complexity heuristic so the quickstart runs with
# no external dependency. It is a stand-in for a measured classifier (the lab
# used llm-d-sc's `complexity` signal); do not quote its accuracy as evidence.

REASONING_MARKERS = (
    "prove", "derive", "why does", "step by step", "justify", "reasoning",
    "induction", "contradiction", "first principles",
)
COMPLEX_MARKERS = (
    "design", "architecture", "compare", "trade-off", "tradeoff", "evaluate",
    "migrate", "multi-", "scal", "fault-tolerant", "end to end",
)


def heuristic_label(text):
    """A local complexity guess: SIMPLE, MEDIUM, COMPLEX or REASONING."""
    lowered = text.lower()
    words = len(lowered.split())
    if any(marker in lowered for marker in REASONING_MARKERS):
        return "REASONING"
    if any(marker in lowered for marker in COMPLEX_MARKERS):
        return "COMPLEX"
    if words > 40 or "\n" in text:
        return "MEDIUM"
    return "SIMPLE"


def http_label(text):
    """Ask a classifier service for a label; None means 'no signal'."""
    if not CLASSIFIER_URL:
        return None
    payload = json.dumps(
        {"model": "router", "messages": [{"role": "user", "content": text}]}
    ).encode("utf-8")
    request = urllib.request.Request(
        CLASSIFIER_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=CLASSIFIER_TIMEOUT) as response:
            body = json.loads(response.read() or b"{}")
        label = body.get("label")
        return label if isinstance(label, str) and label else None
    except Exception:  # noqa: BLE001 - a routing hint must never fail a request
        return None


# --- request inspection -----------------------------------------------------

def prompt_text(body):
    """Return the text to route on: the last user message of a chat request."""
    messages = body.get("messages")
    if isinstance(messages, list):
        for message in reversed(messages):
            if not isinstance(message, dict):
                continue
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = [
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                ]
                return " ".join(part for part in parts if part)
    for key in ("prompt", "input", "text"):
        value = body.get(key)
        if isinstance(value, str):
            return value
    return ""


def has_image(body):
    """True when any message part is an image. No text classifier can see one."""
    for message in body.get("messages") or []:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") in IMAGE_PART_TYPES or "image_url" in part:
                return True
    return False


def looks_like_code(text):
    """Return the name of the first code-structure pattern that matches, or None."""
    for name, pattern in CODE_PATTERNS:
        if pattern.search(text):
            return name
    return None


def estimate_tokens(text):
    """chars/4. An estimate on purpose: the thresholds have slack on both sides."""
    return len(text) // 4


def decide(body):
    """Return (label, detail) for a chat-completions request body.

    Precedence is fixed and tested: VISION beats everything (a vision request
    may carry an image and no text at all); CODE beats the classifier; length
    never overrides MEDIUM/COMPLEX/REASONING, only SIMPLE/UNKNOWN.
    """
    text = prompt_text(body)
    if has_image(body):
        return "VISION", {"rule": "image part present", "classifier": "structural"}
    if not text.strip():
        return "UNKNOWN", {"rule": "no prompt text"}
    code_rule = looks_like_code(text)
    if code_rule:
        return "CODE", {"rule": code_rule, "classifier": "structural"}

    if CLASSIFIER == "http":
        label = http_label(text)
    else:
        label = heuristic_label(text)
    if not label:
        label = "UNKNOWN"

    tokens = estimate_tokens(text)
    if label in NARROW_CONTEXT_LABELS and tokens >= LONG_PROMPT_TOKENS:
        escalated = "XLONG" if tokens >= WIDE_PROMPT_TOKENS else "LONG"
        return escalated, {
            "rule": "prompt exceeds the narrow-context tiers",
            "classifier_label": label,
            "estimated_tokens": tokens,
        }
    return label, {"rule": "classifier", "estimated_tokens": tokens}


# --- configuration ----------------------------------------------------------

def load_config(path=None):
    """Read routes.yaml: labels -> target, plus the default target.

    Each target names the model to request and the env vars that carry its
    base URL and credential, so no backend URL or key is ever in the file::

        default: {model: small, base_url_env: SMALL_BASE_URL, api_key_env: SMALL_API_KEY}
        labels:
          SIMPLE:   {model: small,  ...}
          REASONING: {model: thinker, ...}
    """
    with open(path or CONFIG_PATH, encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    labels = config.get("labels") or {}
    default = config.get("default")
    if not default:
        raise ValueError("routes.yaml must define a default target")
    return labels, default


def target_for(label, labels, default):
    return labels.get(label, default)


# --- forwarding -------------------------------------------------------------

def forward(target, body, path):
    """Send a request to one backend and return (status, headers, body bytes).

    The credential is read from the environment at request time and attached
    here, never stored in the config and never echoed to the client.
    """
    base_url_env = target.get("base_url_env")
    if not base_url_env:
        raise ValueError("target has no base_url_env; routes.yaml is malformed")
    base_url = os.environ.get(base_url_env, "").rstrip("/")
    if not base_url:
        raise ValueError(f"{base_url_env} is not set")
    api_key = os.environ.get(target.get("api_key_env", ""), "")
    prepared = dict(body)
    prepared["model"] = target["model"]
    payload = json.dumps(prepared).encode("utf-8")
    request = urllib.request.Request(
        base_url + path,
        data=payload,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:  # backend said no
        return error.code, dict(error.headers), error.read()


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("semantic-router")

LABELS = {}
DEFAULT = {}

# --- metrics -----------------------------------------------------------------
# The router is in the request path, so it is the one place that sees every
# request AND the `usage` object the backend returns. Token accounting lives
# here rather than in a sidecar: the numbers are already flowing through.
# Prometheus text format, no client library, one lock.

_METRICS_LOCK = threading.Lock()
_METRICS = {
    "requests": {},  # (label, model) -> count
    "tokens_prompt": 0,
    "tokens_completion": 0,
    "errors": 0,
    "duration_count": 0,
    "duration_sum": 0.0,
}


def record_request(label, model, duration, prompt_tokens=0, completion_tokens=0, error=False):
    with _METRICS_LOCK:
        key = (label or "UNKNOWN", model)
        _METRICS["requests"][key] = _METRICS["requests"].get(key, 0) + 1
        _METRICS["tokens_prompt"] += prompt_tokens
        _METRICS["tokens_completion"] += completion_tokens
        _METRICS["errors"] += 1 if error else 0
        _METRICS["duration_count"] += 1
        _METRICS["duration_sum"] += duration


def render_metrics():
    with _METRICS_LOCK:
        lines = []
        for (label, model), count in sorted(_METRICS["requests"].items()):
            lines.append(
                f'semantic_router_requests_total{{label="{label}",model="{model}"}} {count}'
            )
        lines.append(f'semantic_router_tokens_prompt_total {_METRICS["tokens_prompt"]}')
        lines.append(f'semantic_router_tokens_completion_total {_METRICS["tokens_completion"]}')
        lines.append(f'semantic_router_errors_total {_METRICS["errors"]}')
        count = _METRICS["duration_count"]
        total = _METRICS["duration_sum"]
        # histogram: since we only keep sum/count, emit a summary instead
        lines.append(f'semantic_router_request_duration_seconds_sum {total:.6f}')
        lines.append(f'semantic_router_request_duration_seconds_count {count}')
        return "\n".join(lines) + "\n"


def usage_of(response_bytes):
    """Extract prompt/completion tokens from a completion response, if present."""
    try:
        usage = json.loads(response_bytes).get("usage") or {}
        prompt = usage.get("prompt_tokens") or 0
        completion = usage.get("completion_tokens") or 0
        return int(prompt), int(completion)
    except Exception:  # noqa: BLE001 - metrics must never break routing
        return 0, 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _respond(self, status, raw, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path.rstrip("/") in ("/healthz", "/readyz"):
            raw = json.dumps({
                "status": "ok",
                "classifier": CLASSIFIER,
                "labels": sorted(LABELS) or ["default-only"],
            }).encode("utf-8")
            self._respond(200, raw)
            return
        if self.path.rstrip("/") == "/metrics":
            raw = render_metrics().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self._respond(404, b'{"error": "not found"}')

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_POST(self):  # noqa: N802 - http.server naming
        raw = self._read_body()
        if not self.path.startswith("/v1/"):
            self._respond(404, b'{"error": "not found"}')
            return
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            # Not ours to judge: let the default backend reject it properly.
            body = None

        if isinstance(body, dict):
            label, detail = decide(body)
            target = target_for(label, LABELS, DEFAULT)
        else:
            label, target = None, DEFAULT
            detail = {"rule": "unparseable body"}

        started = time.monotonic()
        try:
            status, _, response = forward(target, body or {}, self.path)
        except ValueError as error:
            log.warning("backend not configured: %s", error)
            record_request(label, target["model"], time.monotonic() - started, error=True)
            self._respond(503, json.dumps({"error": str(error)}).encode("utf-8"))
            return
        except Exception as error:  # noqa: BLE001 - never crash the proxy
            log.exception("forward failed")
            record_request(label, target.get("model", "unknown"), time.monotonic() - started, error=True)
            self._respond(502, json.dumps({"error": f"upstream failure: {type(error).__name__}"}).encode("utf-8"))
            return
        duration = time.monotonic() - started
        prompt_tokens, completion_tokens = usage_of(response)
        record_request(label, target["model"], duration, prompt_tokens, completion_tokens)
        log.info(
            "routed label=%s model=%s rule=%s ptok=%d ctok=%d t=%.3fs",
            label, target["model"], detail.get("rule"),
            prompt_tokens, completion_tokens, duration,
        )
        self._respond(
            status,
            response,
            headers={
                "X-Router-Label": label or "UNKNOWN",
                "X-Router-Model": target["model"],
            },
        )

    def log_message(self, fmt, *args):  # silence default per-request noise
        return


class Server(ThreadingHTTPServer):
    """Backlog sized for bursts (the lab measured kernel drops at the default 5)."""

    request_queue_size = int(os.environ.get("ROUTER_BACKLOG", "512"))


def main():
    global LABELS, DEFAULT  # noqa: PLW0603 - process-wide config, set once
    LABELS, DEFAULT = load_config()
    host, _, port = LISTEN.rpartition(":")
    log.info(
        "listening on %s, classifier=%s, labels=%s",
        LISTEN,
        CLASSIFIER,
        ",".join(sorted(LABELS)) or "(default only)",
    )
    Server((host or "0.0.0.0", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
