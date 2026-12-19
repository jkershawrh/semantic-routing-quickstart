# Routing-overhead baseline, 2026-12-19

The benchmark rubric (`tests/benchmark_rubric.yaml`) required this before any
performance claim. Method: paired requests from one in-cluster client
(`maas-api` pod, `rhgaudi3s2`) — the same prompt direct to the MaaS gateway
vs through the semantic router — so the client, network position, and backend
(`qwen25-3b-maas`, `max_tokens: 16`) are identical and the delta is the
router's own cost: proxy hop + label decision + credential injection.

Two passes, because the classifier's behavior differs:

1. **Warm cache** — 30 pairs, identical prompt. llm-d-sc runs
   `LLM_D_SC_CACHE=exact`, so classification is a cache hit.
2. **Cold cache** — 30 pairs, a distinct trivial prompt per pair. This is the
   number that reflects the classifier actually working.

## Results (router-added latency = routed − direct, same request)

| Pass | n | median | mean | p95 | min…max |
|---|---|---|---|---|---|
| Warm cache (identical prompts) | 30 | +13 ms | −3 ms | +204 ms | −521…+295 ms |
| Cold cache (distinct prompts) | 30 | +41 ms | +76 ms | +492 ms | −135…+655 ms |

Backend latency for context: direct p50 was 796 ms in pass 1 and 368 ms in
pass 2 (the CPU model's own variance between runs exceeds the router's entire
cost), with ±150 ms noise within a pass.

## The honest reading

- **Median router overhead is ~40 ms per request with the classifier
  working, ~13 ms with a cache hit** — under 5% of a backend whose own p50 is
  0.4–0.8 s for a 16-token completion.
- **The mean is not a usable number.** The backend's variance (±150 ms) is
  4× the effect being measured, so paired deltas range negative; this is a
  noise-dominated measurement and is reported as such rather than smoothed.
- **The tail is the classifier.** p95 of +492 ms cold is llm-d-sc's gRPC
  variance, not the proxy: the shim's own budget is 2 s and Praxis's selector
  timeout 4 s. A production deployment that cannot tolerate the tail should
  raise the cache's usefulness (real traffic repeats) or budget for it.
- Both passes were verified 200/200 on a pre-flight check before timing;
  the direct path needs the real model name in the body (the gateway derives
  its routing header from the body, not the URL path) — a trap recorded in
  the factory README of the source lab.

## Reproduction

From any pod with both Service DNS paths, 30×:
direct → `POST $GW/ai-models/qwen25-3b-maas/v1/chat/completions`
(`Authorization: Bearer <token>`, `X-MaaS-Subscription: maas-unlimited`);
routed → `POST http://semantic-router.<ns>.svc:8080/v1/chat/completions`
(no credential; the router injects it). Record `%{time_total}`, take the
paired delta.

No credential appears in this file. The direct path used the client pod's own
ServiceAccount token through the `kubernetesTokenReview` branch.
