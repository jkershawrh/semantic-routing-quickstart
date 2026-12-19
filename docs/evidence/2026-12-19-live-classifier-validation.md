# Live validation: the http-classifier mode against llm-d-sc, 2026-12-19

The quickstart's built-in heuristic classifier is a placeholder (see the claim
registry). This records the run that proves the `ROUTER_CLASSIFIER=http` mode
against the measured classifier the pattern was designed around: llm-d-sc's
`complexity` signal, reached through the same gRPC-to-HTTP shim the source lab
runs.

## Setup

| Fact | Value |
|---|---|
| Cluster | `rhgaudi3s2` (OpenShift 5.0.0 / RHOAI 3.5.6) |
| Namespace | `qs-factory` |
| Router | this repo's image, binary-built in-namespace (`sha256:b2d630e0…`) |
| Classifier | `ROUTER_CLASSIFIER=http` → `http://classify-shim.qs-factory.svc.cluster.local:8081/classify` (llm-d-sc `complexity`) |
| Backends | the MaaS gateway's per-model paths, credential from the standing `secret/maas-api-key` |
| Client | one request per tier from the `maas-api` pod, `model: client-sent-name` |

## Results — 8 of 8 routed as configured

| Tier | Label | Model answered | Answer |
|---|---|---|---|
| SIMPLE | SIMPLE | `qwen25-3b-maas` | "The capital of Portugal is Lisbon." |
| MEDIUM | MEDIUM | `qwen3-14b-maas` | CSV answer |
| COMPLEX | COMPLEX | `qwen3-14b-maas` | microservices answer |
| REASONING | REASONING | `qwen3-30b-thinking-maas` | reasoning-only at 256 tokens (expected shape) |
| CODE | CODE | `qwen3-coder-30b-a3b-maas` | refactored query |
| VAGUE→MEDIUM | MEDIUM | `qwen3-14b-maas` | batching tradeoffs |
| VISION | VISION | `qwen3-vl-8b-maas` | "Red" for a red PNG |
| LONG | LONG | `granite-31-8b-cpu-maas` | 200 after ~4.5k-token escalation |

The classify-shim's own log confirms the division of labour:

```
classified chars=32  label=SIMPLE    score=1.000 classifier=complexity
classified chars=51  label=MEDIUM    score=0.989 classifier=complexity
classified chars=92  label=COMPLEX   score=1.000 classifier=complexity
classified chars=58  label=REASONING score=0.999 classifier=complexity
classified chars=60  label=MEDIUM    score=0.998 classifier=complexity
structural label=LONG rule=prompt exceeds the narrow-context tiers
```

VISION and CODE never reach the classifier: the router's structural gates
decide them first. The semantic tiers were answered by llm-d-sc, not the
heuristic — which was the point of the run.

## Two deployment notes, recorded because both cost time

- **`SSL_CERT_FILE` must name the actual mounted key.** The service-ca
  ConfigMap mounts as `service-ca.crt`, not `openshift-service-ca.crt`;
  pointing at the wrong name fails closed with
  `CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`,
  surfacing as `http/502` from the router. Python's `ssl` loads the env var,
  and `cert_store_stats()` is the quick check that it took.
- **The LONG escalation happens in whichever layer sees the label first.** The
  shim also implements the length gate, so a SIMPLE prompt past the threshold
  comes back already escalated. The router's own LONG/XLONG gate is then a
  no-op for that request. Harmless (same thresholds), but a double-gate to
  know about when tuning either side.

## What this establishes

- `ROUTER_CLASSIFIER=http` works end to end against a real measured
  classifier, on a real cluster, with real models behind it.
- The structural gates and the semantic path compose: gates fire before the
  classifier call, so a classifier outage cannot misroute a vision or code
  request.
- The quickstart's OpenAI-compatible proxy contract (advisory `model`,
  `X-Router-Label`/`X-Router-Model`) held against the MaaS gateway, which
  matches on the path form `/ai-models/<model>/v1/chat/completions`.

## What this does not establish

- Routing-overhead numbers (benchmark rubric still empty).
- Anything about a non-admin caller: the standing `kube:admin`-minted key
  served every request.
- The heuristic's accuracy — still unmeasured, still unquoted.
