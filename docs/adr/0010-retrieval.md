# ADR-0010: Hybrid retrieval, RRF, reranker, embeddings

- Status: proposed · Date: 2026-12-06

## Context
Q&A must retrieve the exact clause/table row and refuse when unsupported.

## Options
1. Vector only. 2. FTS only. 3. **Hybrid (pgvector + tsvector) with Reciprocal Rank Fusion + cross-encoder rerank**. 4. Hybrid without reranker.
Embeddings: A. **provider/open-weight behind interface** (default open-weight `bge`-family via sentence-transformers so self-host works day one; hosted embedding optional). Reranker: `bge-reranker` family, local.

## Failure modes
1. Misses exact identifiers (clause numbers, invoice ids).
2. Misses paraphrases.
3. Reranker adds CPU latency (~50–200 ms for 20 pairs); RRF k needs tuning.
4. Lower top-k precision.
A. Changing embedding model requires re-indexing everything; dimension fixed per column.

## Decision
Option 3 with RRF k=60, top-50 from each retriever, rerank top-20, answer with top-8. Refusal when max rerank score < τ_ret (fit on Q&A dev set) or any citation fails verification.

## Mitigations
`embedding_model` stored per chunk; re-index job; baseline "no reranker" kept as an eval arm; latency budget tracked.

## How we'll know it was wrong
Reranker improves recall@5 by < 2 pts (then drop it), or correct-refusal rate < 90% on unanswerable questions.
