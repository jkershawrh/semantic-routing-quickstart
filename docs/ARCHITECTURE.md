# Semantic Routing — Architecture

Client traffic enters one OpenAI-compatible endpoint. The router inspects each request's content — image presence, code structure, prompt length, and a pluggable complexity classifier — labels it, and forwards it to the backend model that label calls for. The response is stamped with the routing decision and the router's own traffic is exposed as Prometheus metrics.

```mermaid
flowchart LR
    Client([Client<br/>POST /v1/chat/completions]) --> Router

    subgraph Router["Semantic Router"]
        Gates{{"Structural gates<br/>VISION · CODE · LONG/XLONG"}}
        Classifier[/"Classifier<br/>heuristic or http<br/>SIMPLE / MEDIUM / COMPLEX / REASONING"/]
        Policy[/"routes.yaml<br/>label → model → env vars"/]
    end

    Router --> Backend([Backend Model<br/>OpenShift AI / vLLM / MaaS<br/>per label])

    Backend -- "usage: prompt_tokens,<br/>completion_tokens" --> Router
    Router --> Headers[/"Response headers<br/>X-Router-Label<br/>X-Router-Model"/]
    Router --> Metrics[/"Prometheus /metrics<br/>counts, tokens, errors, latency"/]

    classDef client fill:#EEF2FF,stroke:#4F46E5;
    classDef router fill:#1E1B4B,stroke:#1E2761,color:#fff;
    class Client client;
    class Router router
```

Re-export the image committed at `docs/images/architecture.svg`:

```bash
npx --yes @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg
# or extract the block above to /tmp/mermaid.mmd and render:
# npx @mermaid-js/mermaid-cli -i /tmp/mermaid.mmd -o docs/images/architecture.svg
```

No secret store is required to render — `mermaid-cli` is sufficient.

## Honesty rules (the contract this diagram encodes)

Every rule is tested:

* Structural gates fire **before** any classifier call — a text classifier cannot see an image; code structure is matched structurally, not semantically.
* Unknown label → default route; classifier down → default route (fail-open, never rejects).
* The router overwrites the client `model` and stamps `X-Router-Label` / `X-Router-Model` on the response.
* Backend URLs and credentials are never in `routes.yaml`; they arrive via env vars from a Secret.
