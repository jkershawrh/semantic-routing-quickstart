# Route every request to the model it deserves

**Semantic routing** puts one OpenAI-compatible endpoint in front of many model
backends and picks the backend from the request's *content*: trivial questions
stop paying for a flagship model, code goes to a coder, images go to a
multimodal model, and huge prompts stop dying on small context windows. The
client never names the model — the content does.

```
client ──POST /v1/chat/completions──▶ semantic-router ──▶ the backend that label calls for
                                          │
                                          ├─ image part?            ──▶ VISION
                                          ├─ code structure?        ──▶ CODE
                                          ├─ ~3.5k / ~7k tokens?    ──▶ LONG / XLONG
                                          └─ otherwise, classified: ──▶ SIMPLE / MEDIUM / COMPLEX / REASONING
```

The response carries `X-Router-Label` and `X-Router-Model`, so every routing
decision is observable, and the `model` in the response body names the backend
that actually answered. The router also **tracks its own traffic**: `/metrics`
exports request counts per label and model, prompt/completion token totals
parsed from the `usage` objects flowing through, error counts, and a request
duration summary — scrape it with any Prometheus-compatible PodMonitor.

This is the generalization of a pattern proven with seven models on a
single-node OpenShift lab ([evidence trail][lab]). Four of the nine labels are
decided **structurally, without any classifier**, because a measured attempt to
decide them semantically failed for structural reasons:

- **VISION** — a text classifier cannot see an image part.
- **CODE** — a learned code taxonomy measured a 0.030 median margin (against
  ~1.0 for complexity) and labelled *"summarize this document"* as CODE. The
  shipped rule matches code *structure*: fenced blocks, declarations, imports,
  tracebacks, SQL, `file.py:123`, runtime errors, and a narrow
  verb-of-making + artefact shape.
- **LONG / XLONG** — decided *after* classification, because length does not
  make a prompt complex; it only disqualifies small context windows. A
  COMPLEX prompt of 15k tokens keeps its route.

## Run it locally (two mock backends, zero credentials)

```sh
docker compose up -d   # or: podman compose up -d
curl -s localhost:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"whatever","messages":[{"role":"user","content":"What is the capital of Portugal?"}],"max_tokens":8}'
```

The mock backends echo the model they were asked for, so the response's
`"model": "small-model"` — not `"whatever"` — is the proof the router decided.

Without containers, the integration test does the same thing in-process:

```sh
python3 -m pip install pyyaml pytest
make test-all
```

## Wire it to real models

1. Point each backend's env vars at any OpenAI-compatible endpoint:

```sh
export SMALL_BASE_URL=http://vllm-small.example:8000 SMALL_API_KEY=...
export THINKING_BASE_URL=http://thinking.example:8000 THINKING_API_KEY=...
# ...one pair per backend in src/routes.yaml
```

2. Edit `src/routes.yaml` — the label→model map is the entire policy. URLs and
   keys are **never** in this file: each target names the env vars that carry
   them.

3. Run the router: `ROUTER_CONFIG=src/routes.yaml python3 src/router.py`.

The same map deploys to OpenShift via the Helm chart; backend URLs and keys
arrive from a Secret (`chart/values.yaml` → `backendSecret`).

## The contract

| Env var | Meaning |
|---|---|
| `ROUTER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `ROUTER_CONFIG` | path to the routes.yaml policy |
| `ROUTER_CLASSIFIER` | `heuristic` (default, zero-dependency) or `http` |
| `ROUTER_CLASSIFIER_URL` | a service answering `{"label": ..., "score": ...}` |
| `<NAME>_BASE_URL` / `<NAME>_API_KEY` | per-backend endpoint and credential, named by routes.yaml |

Fail-open by design: a classifier that is down degrades to the default route;
the router never rejects a request because routing failed. The backend still
validates everything itself.

## What this does not claim

- **The built-in heuristic classifier is not accurate — it is a placeholder**
  so the quickstart runs with zero dependencies. Do not quote accuracy numbers
  for it. For production semantics, point `ROUTER_CLASSIFIER=http` at a
  measured classifier (the source lab uses [llm-d-sc][sc] over a small shim).
- **Routing overhead is unmeasured** until the benchmark rubric
  (`tests/benchmark_rubric.yaml`) has a recorded baseline. No performance
  claim is made.
- **Vision requests are routed, not served**: the VISION backend must be a
  multimodal model; the router only sends image parts through untouched.
- A code request phrased as pure prose ("help me with my auth module") routes
  as chat. Name the coder explicitly when that matters.

## Provenance

Generalized from `spike/semantic-routing/` in the [Praxis AI Gateway lab][lab],
where all seven models were verified routing through the nine labels
(2026-12-18, `rhgaudi3s2`), including the negative results that shaped the
structural gates above.

[lab]: https://github.com/jkershawrh/praxis-lab
[sc]: https://github.com/llm-d-incubation/llm-d-semantic-classifier

Licensed under the [Apache License 2.0](LICENSE).
