# ADR-0007: LLM access — own interface, direct SDKs, strict structured outputs

- Status: accepted (M0 review) · Date: 2026-12-06

## Context
Extraction, classification tie-breaks, contract reduce, Q&A answers and holdout pre-labeling need an LLM. Confidential customers need a self-hosted mode. The spec forbids orchestration frameworks without need.

## Options
1. **Thin in-house, provider-agnostic `LLMClient` interface** (`complete_structured(messages, schema, purpose, budget)`), adapters: Anthropic SDK (hosted pipeline), a non-Anthropic provider SDK (holdout pre-labeler), OpenAI-compatible HTTP for vLLM/Ollama (self-host).
2. LangChain / LlamaIndex.
3. LiteLLM proxy.

## Failure modes
1. We own retries, cost accounting and schema handling; self-hosted models may not enforce JSON schemas as strictly (vLLM guided decoding does; Ollama `format` schema is weaker).
2. Large dependency surface, abstraction churn, hidden prompts, harder to record exact versions — no concrete need.
3. Extra service; another place where requests/keys can leak; partial feature parity for structured outputs.

## Decision
Option 1.
- **Provider-agnostic**: pipeline code depends only on `LLMClient`; model per purpose (`classify`, `extract`, `reduce`, `answer`, `prelabel`) is configuration, not code.
- **Extraction / reduce / answer model: not fixed yet.** In M4 the baseline runs with both `claude-sonnet-5-5` and `claude-opus-5-5` (structured outputs via `output_config.format` with our JSON Schema, explicit `output_config.effort`); the choice is made on accuracy vs cost per document and recorded in a follow-up ADR.
- **Page-type tie-breaks**: Claude Haiku 5.5 (`claude-haiku-5-5`), enum-constrained output (cheap, high volume).
- **Pre-labeler for the real holdout**: a **non-Anthropic** model (an OpenAI or Google model, pinned version recorded in the label manifest), for independence from the pipeline model family. A second labeler may be added for disagreement detection.
- **Self-host**: vLLM (GPU) with guided JSON decoding; Ollama for laptops/dev. Open-weight model chosen by eval in M9.
- **Sampling / determinism (amends spec §2.3, §4.2 stage 6 and edge case 24)**: the spec asked for temperature 0. Current Claude models reject sampling parameters, so hosted adapters do not send them. Reproducibility instead comes from: (a) pinning exact model ids/versions in config, (b) storing model, model version, prompt version and schema version with every result (`llm_calls`, `extractions`), (c) caching responses keyed by request hash so eval runs replay exactly, and (d) self-consistency checks on uncertain fields. Adapters for providers that accept it (self-host, pre-labeler) still set temperature 0.
- Embeddings and reranker get the same interface pattern (ADR-0010).

## Mitigations
- Every call writes `llm_calls` (model, version, prompt version, schema version, params, tokens, latency, cost, stop_reason, response body key).
- Typed error handling: rate limit/overload → backoff with jitter + optional fallback model; `refusal`/`max_tokens` stop reasons → bounded retry then `failed_stage`; schema-invalid output re-validated locally even when the provider guarantees it.
- Pre-call budget check against the per-document cap.
- Prompt-injection posture: instructions only in system; document inside `<document>` delimiters labelled untrusted; extraction has no tools.
- Contract test suite runs every adapter against the same fixtures.

## How we'll know it was wrong
Schema-invalid rate > 0.5% of calls, cost/doc above cap on > 5% of docs, or a self-host model > 10 pts F1 below hosted with no path to close it.
