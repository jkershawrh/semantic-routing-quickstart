# Route AI requests by content with semantic-aware routing
> ✅ Published on [docs.redhat.com/learn/ai-quickstarts](https://www.docs.redhat.com/learn/ai-quickstarts) — part of the **Red Hat AI Quickstart** catalog. Source: `rhpds/showroom` via `ai-quickstart-pub`.

Route every AI request to the right model on Red Hat OpenShift — chat, code, and vision sorted by content, no app code changes.

## Table of Contents

- [Overview](#overview)
- [Detailed description](#detailed-description)
  - [See it in action](#see-it-in-action)
  - [Architecture diagrams](#architecture-diagrams)
- [Requirements](#requirements)
  - [Minimum hardware requirements](#minimum-hardware-requirements)
  - [Minimum software requirements](#minimum-software-requirements)
  - [Required user permissions](#required-user-permissions)
- [Deploy](#deploy)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Validating the deployment](#validating-the-deployment)
  - [Delete](#delete)
- [Repository structure](#repository-structure)
- [References](#references)
- [Technical details](#technical-details)
- [Tags](#tags)

## Overview

Teams serving many AI use cases through one gateway overpay when every request hits the flagship model — or under-serve specialized needs like code and vision. This quickstart puts one OpenAI-compatible endpoint in front of many model backends and routes each request by what it actually contains: trivial questions to a small model, code to a coder, images to a multimodal model, and long prompts to wide-context models. Platform and app teams get lower cost and better quality without changing application code.

## Detailed description

Organizations that front multiple models with a single gateway often route by round-robin or by letting the client name the model. Both miss the point: a short factual question does not need the flagship model, a code review does need a coder, and an image part is invisible to a text classifier. Bills concentrate on the most expensive model, specialized models sit idle, and long prompts fail on small context windows.

This quickstart deploys a semantic router on Red Hat OpenShift. The router is OpenAI-compatible — clients change only the base URL — and decides the backend from the request's content. Four labels are decided structurally, without any classifier: VISION (image part present), CODE (code structure in the prompt), and LONG/XLONG (estimated token length past ~3.5k/~7k). Everything else is classified as SIMPLE, MEDIUM, COMPLEX, or REASONING. The label selects the backend via `src/routes.yaml`; the router overwrites the client-supplied `model` and stamps the response with `X-Router-Label` and `X-Router-Model` so every decision is observable. A `/metrics` endpoint exposes per-label and per-model counts, token totals, errors, and latency for Prometheus.

Typical deployment: platform engineers operate the router and the label-to-backend map; application teams call one endpoint and get the right model automatically. In a workshop, the routing is visible in one `curl` — the response's `model` field names the backend that actually answered, not the one the client sent.

### See it in action

Live validation on `rhgaudi3s2` verified routing through seven models and all nine labels (`docs/evidence/2026-12-19-live-classifier-validation.md`):

* **Interactive demo:** After install, send prompts via the router Route — trivial, code, and reasoning prompts each land on their mapped backend; check `X-Router-Label` and `X-Router-Model` on every response. See [Validating the deployment](#validating-the-deployment).
* **API demo (3 min):** `curl` the router with and without an image part, with a fenced code block, and with a long prompt — each returns the label's backend. Same `curl` sequence works locally via `docker compose up`.
* **Walkthrough:** [Architecture & workflow](docs/ARCHITECTURE.md) describes structural gates, classifier modes, and the label→model map.

### Architecture diagrams

![Client requests flow through the semantic router to the backend model that the request's content calls for, with metrics and routing headers](docs/images/architecture.svg)

*Architecture: client → semantic router (OpenAI-compatible) → backend model selected by label. Structural gates (vision, code, length) fire before any classifier; the label→model map is `routes.yaml`. Backends may be Red Hat OpenShift AI or another OpenAI-compatible endpoint (customer choice). The router emits `X-Router-Label` / `X-Router-Model` and Prometheus `/metrics`.*

Diagram source: `docs/ARCHITECTURE.md`'s `flowchart LR` (Client → Router → Backend, structural gates + classifier → policy → routing headers + metrics). Re-export with `npx @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg`.

## Requirements

### Minimum hardware requirements

**Application (router):**

* CPU: 100m request / 1000m limit
* Memory: 128Mi request / 512Mi limit
* No GPU required
* No persistent storage required

**Model backend(s):** bring at least one OpenAI-compatible inference endpoint (e.g., vLLM, TGI, or Red Hat OpenShift AI-served model). Do not deploy models as part of this quickstart unless you intentionally want a self-contained demo.

> **Note:** If you bring your own model via MaaS (Model as a Service), GPU is not required on the router host.

### Minimum software requirements

* Red Hat OpenShift 4.14 or later (tested: 4.16+)
* Red Hat OpenShift AI 2.22 or later, *or* another reachable OpenAI-compatible model endpoint
* `oc` CLI 4.14+ (authenticated to your cluster)
* `helm` CLI 3.12+
* Python 3.11+ on the workstation for local validation (`make test-all`)

### Required user permissions

This quickstart is deployable by **regular project users with standard permissions** — no cluster-admin access required.

Sufficient permissions:

* Create a project/namespace on the target cluster
* Create Deployments, Services, Routes, Secrets, and ConfigMaps inside that namespace
* Deploy Helm charts to that namespace

No `ClusterRole` or cluster-scoped creation is needed by the chart.

## Deploy

### Prerequisites

Before deploying, ensure you have:

* Access to a Red Hat OpenShift cluster (meet [Minimum software requirements](#minimum-software-requirements))
* `oc` and `helm` CLIs installed and `oc` logged in (`oc whoami` succeeds)
* At least one reachable OpenAI-compatible model endpoint and, if private, an API key or token for it
* Network egress from the router pod to your model endpoints and (if `ROUTER_CLASSIFIER=http`) to your classifier service

### Installation

1. Clone the repository:

   ```bash
   git clone https://github.com/jkershawrh/semantic-routing-quickstart.git
   cd semantic-routing-quickstart
   ```

2. Create a new project:

   ```bash
   PROJECT="semantic-routing-demo"
   oc new-project ${PROJECT}
   ```

3. Create a secret for backend credentials — each backend in `src/routes.yaml` names the env vars that carry its URL and key (e.g., `SMALL_BASE_URL` / `SMALL_API_KEY`):

   ```bash
   oc create secret generic semantic-router-backends \
     --from-literal=SMALL_BASE_URL="https://your-small-model.example.com" \
     --from-literal=SMALL_API_KEY="YOUR_KEY" \
     --from-literal=CODER_BASE_URL="https://your-coder.example.com" \
     --from-literal=CODER_API_KEY="YOUR_KEY"
   # add one pair per backend in src/routes.yaml
   ```

   Skip keys for unauthenticated endpoints; omit the `*_API_KEY` entries.

4. Install with Helm:

   ```bash
   helm install router ./chart --namespace ${PROJECT}
   ```

   To point at a custom policy, override the inlined config:

   ```bash
   helm upgrade router ./chart --namespace ${PROJECT} \
     --set-file router.config="$(pwd)/src/routes.yaml"
   ```

   Each target in `src/routes.yaml` names the env vars (`base_url_env` / `api_key_env`) — URLs and keys are never in the file. See [The contract](#the-contract) for the full env var table.

5. Wait for rollout:

   ```bash
   oc rollout status deploy/router -n ${PROJECT} --timeout=180s
   ```

#### Testing model access (before deploying)

Verify your endpoint is reachable **before** installing the chart:

```bash
oc run test-model-access --rm -it --restart=Never \
  --image=registry.access.redhat.com/ubi9/ubi-minimal:latest \
  -- /bin/sh -c 'curl -sf --max-time 10 \
    -H "Authorization: Bearer YOUR_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\": \"YOUR_MODEL_NAME\", \"messages\": [{\"role\": \"user\", \"content\": \"Say hello in one word.\"}], \"max_tokens\": 10}" \
    "YOUR_MODEL_ENDPOINT/v1/chat/completions" && echo SUCCESS || echo FAILED'
```

### Validating the deployment

1. Check pods:

   ```bash
   oc get pods -n ${PROJECT}
   # expect: router-... 1/1 Running
   ```

2. Get the router URL (OpenShift Route, edge TLS):

   ```bash
   ROUTER_URL="https://$(oc get route router -n ${PROJECT} -o jsonpath='{.spec.host}')"
   echo "${ROUTER_URL}"
   ```

3. Send one routed request and inspect the routing headers:

   ```bash
   curl -sf -i -H 'Content-Type: application/json' \
     -d '{"model":"whatever","messages":[{"role":"user","content":"What is the capital of Portugal?"}],"max_tokens":32}' \
     "${ROUTER_URL}/v1/chat/completions" | head -20
   ```

   Expected: a normal OpenAI chat-completions response plus `X-Router-Label` and `X-Router-Model` headers; the `model` field in the body names the backend that actually answered. See `docs/ARCHITECTURE.md` for the label set.

4. (Optional) Run the included Helm test:

   ```bash
   helm test router --namespace ${PROJECT}
   ```

### Delete

Remove the deployment and, optionally, its project:

```bash
helm uninstall router --namespace ${PROJECT}
oc delete project ${PROJECT}  # if you created it for this demo
```

Manually created `semantic-router-backends` secrets are removed with the project. No cluster-scoped resources remain (the chart creates none).

## Repository structure

```
.
├── chart/                    # Helm chart
│   ├── Chart.yaml            # Chart metadata + appVersion
│   ├── values.yaml           # Resource defaults, classifier, backendSecret, policy
│   └── templates/            # Deployment, Service, Route, ConfigMap, helpers, tests
├── contracts/                # OpenAPI contract(s) for the router's public surface
│   └── openapi/
├── docs/
│   ├── images/               # Architecture diagrams & screenshots (keep < 200 KiB each)
│   │   └── architecture.svg  # Re-export via mermaid-cli when diagram changes
│   ├── ARCHITECTURE.md       # Router internals (structural gates, classifier modes)
│   └── evidence/             # Live-validation bundles
├── src/
│   ├── router.py             # The router — OpenAI-compatible, label → backend
│   ├── routes.yaml           # Label→model map (env vars only, no URLs)
│   ├── Containerfile         # UBI-based image (non-root, readOnlyRootFilesystem)
│   └── requirements.txt
└── tests/                    # Five-stage validation matrix (CDD→publication, red/green)
```

## References

* [Red Hat OpenShift AI — Model serving](https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed/latest/html/serving_models_in_red_hat_openshift_ai/index)
* [Red Hat OpenShift AI — MaaS/data plane](https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed/latest/html/serving_models_in_red_hat_openshift_ai/deploying-models-on-nvidi-a-accelerator)
* [OpenAI Chat Completions reference](https://platform.openai.com/docs/api-reference/chat) — the contract the router implements
* [llm-d](https://github.com/llm-d) and [Praxis AI Gateway](https://github.com/rh-ai-quickstart/ai-gateway-for-model-access) — related governed-routing work in this org

## Technical details

The router's behavior is the label policy in `src/routes.yaml` plus three rules (tested):

* **Structural first** — VISION (image part), CODE (code structure), LONG/XLONG (token length) are decided without any classifier, because a classifier cannot see an image and measured CODE semantics failed structurally.
* **Semantic second** — all other prompts are labeled SIMPLE, MEDIUM, COMPLEX, or REASONING by the configured classifier (`heuristic` locally, `http` for a measured classifier like llm-d-sc).
* **Report** — the router overwrites the client `model`, stamps `X-Router-Label` / `X-Router-Model`, and exposes `GET /metrics` per label and model.

Honesty rules (tested and part of the grade): structural gates fire before the classifier; the heuristic classifier is a placeholder, not an accurate model; fail-open on classifier errors; backend URLs and credentials are never in `routes.yaml`.

Evidence-driven quality model: `tests/validation_matrix.yaml` → `tests/claim_registry.yaml` → BDD scenarios → `tests/competency_rubric.yaml`, exercised as red/green per `docs/ARCHITECTURE.md`.

## What this does not claim

The validation follows the same honesty rules the router enforces. Each rule is tested and part of the factory's grade:

* The built-in heuristic classifier **does not** guarantee accuracy — it is a placeholder so the quickstart runs with zero dependencies. Do not quote accuracy numbers for it. For production semantics, point `ROUTER_CLASSIFIER=http` at a measured classifier (e.g., llm-d-sc via a shim).
* Routing overhead **does not** have a quoted claim until the benchmark rubric (`tests/benchmark_rubric.yaml`) has a recorded baseline on your target cluster. See `docs/evidence/2026-12-19-routing-overhead-baseline.md` for the current measurement.
* Vision requests **does not** imply the router serves them: the VISION backend must be a multimodal model; the router only sends image parts through untouched.
* A code request phrased as pure prose **does not** guarantee CODE routing — name the coder explicitly when that matters.

See `tests/claim_registry.yaml` for the full honesty matrix.

## The contract

The router's environment is the proxy's contract with its operator. Every expected key must be set either in the Helm `values.yaml` or as an environment variable:

| Env var | Meaning |
|---|---|
| `ROUTER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `ROUTER_CONFIG` | path to the routes.yaml policy |
| `ROUTER_CLASSIFIER` | `heuristic` (default, zero-dependency) or `http` |
| `ROUTER_CLASSIFIER_URL` | a service answering `{"label": ..., "score": ...}` |
| `SMALL_BASE_URL` / `SMALL_API_KEY` | per-backend endpoint and credential, named by routes.yaml |
| `<NAME>_BASE_URL` / `<NAME>_API_KEY` | per-backend endpoint and credential, named by routes.yaml |

Fail-open by design: a classifier that is down degrades to the default route; the router never rejects a request because routing failed. The backend still validates everything itself.

## Tags

* **Title:** Route AI requests by content with semantic-aware routing
* **Description:** Route every AI request to the right model on Red Hat OpenShift — chat, code, and vision sorted by content, no app code changes.
* **Industry:** IT Operations
* **Product:** Red Hat OpenShift AI
* **Use case:** Intelligent Routing
* **Partner:** N/A

---

### Attribution & maintenance plan

* **Attribution:** This implementation adapts the **semantic routing** evidence and label discipline from the `praxis-lab` Praxis AI Gateway lab (Red Hat AI Gateway for Model Access, `rh-ai-quickstart/ai-gateway-for-model-access`) and llm-d incubation work on the semantic classifier where noted in `docs/ARCHITECTURE.md`. The router design is original to this repo.
* **Maintenance plan:** Owned by the praxis-lab factory contributors under `jkershawrh/praxis-lab`'s maintainers. The chart's `appVersion` tracks the router image; model-endpoint compatibility is validated against Red Hat OpenShift AI's pinned service versions in `docs/ARCHITECTURE.md`. Issues and PRs welcome; releases follow `CHANGELOG.md` when present.

> **Status:** `work-in-progress` — not yet submitted to the AI Quickstart Catalog. See `docs/ATTRIBUTION.md` for contributor attributions; `docs/images/architecture.svg` is mermaid-rendered from `docs/ARCHITECTURE.md`.