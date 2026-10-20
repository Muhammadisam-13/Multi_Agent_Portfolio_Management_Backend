# Current task: retrieval-augmented generation (RAG) over the as-of bundle (Isam, from 2026-10-20)

Decision: D19 (`docs/decisions.md`). Status: `docs/status.md`. API reference: `docs/api.md`.

## Goal
For a ticker, an as-of date and a question: retrieve the most relevant evidence from that as-of bundle, give it to the local model,
and get back a structured answer in which every claim cites evidence IDs.

## Pipeline
```
EvidenceBundle(ticker, as_of)
  -> chunking (long documents split into chunks)
  -> retrieval (BM25 baseline; embeddings only if BM25 recall is not good enough)
  -> prompt: evidence formatted as "[id] text"
  -> LLM interface with JSON-schema output: claims (each with cited evidence IDs) plus an overall stance
  -> citation validation
```

## What already exists on `main` (checked 2026-10-20; build on it, do not rebuild it)
- **As-of bundles** with no look-ahead and ticker isolation: `SnapshotStore.bundle()` (`mizan/retrieval/`).
- **BM25**, plain and normalized (normalized is the default, D15), recall@k / MRR (`mizan/retrieval/metrics.py`,
  `evaluate.py`), two gold sets (`eval/gold_demo-v2.json`, `eval/gold_heldout_demo-v3.json`; labels written by the assistant, not reviewed).
- **Token-budgeted context selection:** `select_context` (`mizan/retrieval/context.py`): recent prices and results first, then BM25-ranked
  items, then the newest of the rest. Token counts are estimates (3 characters per token), not a tokenizer.
- **`ask()` and `POST /ask`** (`mizan/llm/ask.py`, D13): "[id] date | type | source" prompt, JSON-schema answer (`answer`, `claims` with
  `evidence_ids`, `insufficient_evidence`), every cited id checked against the evidence shown, one corrective retry, then 502.
  Temperature 0 and seed 42 through `OllamaClient`. Tested with `FakeLLM`; **not yet re-run on the real model** after the 2026-10-16 fix.
- **Partial chunking:** periodic reports and investor decks are already split into passages with their own ids
  (`<T>-REPORT-<doc>-p<page>-<n>`, `<T>-DECK-<doc>-p<page>`). Long announcement PDFs are **not** chunked: only their opening is kept
  (`<T>-ANN-<doc>`).

So the new work is mainly: chunking announcements (and checking the report passages), retrieval over chunks with metrics,
a stance field, real-model runs with token measurements, and evaluation of the generated answers.

## Rules
- Retrieve only from the as-of bundle: no look-ahead, same ticker isolation (ticker plus MACRO).
- Long documents (announcement PDFs) are split into chunks that keep the parent evidence ID, a chunk ID (parent id plus `#n`, e.g.
  `OGDC-ANN-12345#2`) and the parent's date. Chunks are never dated later than their parent.
- Every cited ID must exist in the retrieved set. Invalid citations are flagged, never silently accepted.
- If no relevant evidence is found, the model says so (`insufficient_evidence`) rather than answering from its own knowledge.
- Prompt plus evidence must fit the model's context on our 10 GB GPU: measure tokens (the server's `prompt_tokens`, not only the
  estimate) and cap top-k accordingly.
- Embeddings and any vector index run locally (in memory with numpy, or FAISS), never a cloud vector database. One index per snapshot,
  rebuilt deterministically.
- Fixed seed and low temperature. All model calls go through the `LLM` interface (`mizan/llm/`). Tests use `FakeLLM` and run on CPU.
- Keep the output schema close to the planned agent-turn format (claim, cited evidence IDs, stance), so it feeds the later debate and
  faithfulness work. Adding `stance` changes the `/ask` response: agree it with the frontend teammate first.

## Evaluation
- **Retrieval:** a gold set of hand-labelled queries -> expected evidence IDs; log recall@k and MRR. Extend the existing gold sets to
  chunk-level IDs, and have a team member review the labels.
- **Generation:** citation validity rate (cited IDs that exist in the retrieved set), share of claims with at least one citation, and
  correct "no evidence" behaviour on questions the bundle cannot answer.
- Results are written to a file on every run (with the snapshot, model tag, quantisation, budget and date).

## API
Answers are served from the snapshot and caches only (D11). `POST /ask` (`{ticker, as_of, question}`) already exists and the Flutter app
may already call it, so the recommended path is to extend its response (for example with `stance`) rather than add a second route such as
`POST /tickers/{ticker}/ask`. Agree the response shape with the frontend teammate through `/docs`.

## Coordination
- The model-benchmarking teammate uses the same `LLM` interface and a fixed set of RAG test questions, so latency and quality are compared
  like-for-like. Results go in `docs/model-benchmarks.md`.
- Record the model and quantisation for every reported result. Switching models changes results, so pick one model for the faithfulness
  experiments and note it in `docs/decisions.md`.
- The chart teammate needs `GET /tickers/{ticker}/prices?start=&end=`. It exists and returns cached daily OHLCV rows for a date range
  (`docs/api.md`, endpoint 5). Prices are cached only up to 2026-10-13 (D16).

## Steps (commit after each)
1. Chunking of long announcement documents + tests (chunk ids, parent id, dates, no look-ahead).
2. BM25 over chunks + gold-set metrics (recall@k, MRR) written to a results file.
3. Prompt builder + JSON schema (with stance) + citation validator, extending `mizan/llm/ask.py`; `FakeLLM` tests.
4. Real local-model run + token budget check (record model tag, quantisation, `prompt_tokens`, latency).
5. API endpoint changes + tests.
6. Embeddings only if BM25 recall is not good enough.
