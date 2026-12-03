# Current task: retrieval-augmented generation (RAG) over the as-of bundle (Isam, from 2026-10-20)

> **Banner (2026-12-03):** written on 2026-10-20, before FaithfulTrader was brought in (D19) and before the data-layer decision (D23, a central
> Postgres run by Isam). The vector-database parts ("no vector database", numpy index) and "index stored only on the GPU box" are **under review**;
> pgvector inside the same Postgres is an open suggestion, not a decision. Nothing below was started or re-checked on 2026-12-03 except the
> endpoint list in `docs/api.md`.

Decisions: D22 (post-mid plan, drafted as D19), D20 (hybrid search), D21 (the GPU box is the shared backend). Status: `docs/status.md`.
API reference: `docs/api.md`.

## Goal
For a ticker, an as-of date and a question: retrieve the most relevant evidence from that as-of bundle, give it to the local model,
and get back a structured answer in which every claim cites evidence IDs.

## Pipeline
```
EvidenceBundle(ticker, as_of)
  -> chunking (long documents split into chunks)
  -> hybrid retrieval: BM25 + local embeddings, scores combined (D20)
  -> prompt: evidence formatted as "[id] text"
  -> LLM interface with JSON-schema output: claims (each with cited evidence IDs) plus an overall stance
  -> citation validation
```

## What already exists on `main` (checked 2026-10-20; build on it, do not rebuild it)
- **As-of bundles** with no look-ahead and ticker isolation: `SnapshotStore.bundle()` (`mizan/retrieval/store.py`).
- **BM25**, plain and normalized (normalized is the default, D15), recall@k / MRR (`mizan/retrieval/metrics.py`,
  `evaluate.py`), two gold sets (`eval/gold_demo-v2.json`, `eval/gold_heldout_demo-v3.json`; labels written by the assistant, not reviewed).
  Held-out recall@5 is 0.78; the known misses are paraphrases ("money paid out to shareholders" does not find dividend items).
- **Token-budgeted context selection:** `select_context` (`mizan/retrieval/context.py`): recent prices and results first, then BM25-ranked
  items, then the newest of the rest. Token counts are estimates (3 characters per token), not a tokenizer.
- **`ask()` and `POST /ask`** (`mizan/llm/ask.py`, D13): "[id] date | type | source" prompt, JSON-schema answer (`answer`, `claims` with
  `evidence_ids`, `insufficient_evidence`), every cited id checked against the evidence shown, one corrective retry, then 502.
  Temperature 0 and seed 42 through `OllamaClient`. Tested with `FakeLLM`; **not yet re-run on the real model** after the 2026-10-16 fix.
- **Partial chunking:** periodic reports and investor decks are already split into passages with their own ids
  (`<T>-REPORT-<doc>-p<page>-<n>`, `<T>-DECK-<doc>-p<page>`). Announcements are not chunked. On `demo-v3`, 23 announcement texts are
  cut at 2,000 characters and 24 documents longer than 8 pages keep only their first 1,800 characters (`<T>-ANN-<doc>`).
- **Where the evidence budget goes:** with `num_ctx` 4096 and a 1024-token output cap, about 2,500 tokens are left for evidence, and
  daily price rows are 17-48% of a bundle's characters.

## Rules
- Retrieve only from the as-of bundle: no look-ahead, same ticker isolation (ticker plus MACRO). Hybrid scoring ranks items of the
  bundle; it never adds items from outside it.
- Long documents (announcement PDFs) are split into chunks that keep the parent evidence ID, a chunk ID (parent id plus `#n`, e.g.
  `OGDC-ANN-12345#2`) and the parent's date. Chunks are never dated later than their parent.
- Every cited ID must exist in the retrieved set. Invalid citations are flagged, never silently accepted.
- If no relevant evidence is found, the model says so (`insufficient_evidence`) rather than answering from its own knowledge.
- Prompt plus evidence must fit the model's context on our 10 GB GPU: measure tokens (the server's `prompt_tokens`, not only the
  estimate) and cap top-k accordingly.
- Embeddings run locally (an embedding model through Ollama on the GPU box, or a small model on CPU) and are stored as a numpy index,
  one per snapshot, next to the snapshot, rebuilt deterministically (same model, same text, same order). The index file holds PSX-derived
  data, so it stays untracked like `items.jsonl`; record the embedding model and a hash in the snapshot's notes. No vector database,
  local or cloud (D20, D21).
- Fixed seed and low temperature. All model calls (chat and embeddings) go through the `LLM` interface (`mizan/llm/`). Tests use
  `FakeLLM` (and a fake embedder) and run on CPU.
- Keep the output schema close to the planned agent-turn format (claim, cited evidence IDs, stance), so it feeds the later debate and
  faithfulness work. Adding `stance` changes the `/ask` response: agree it with the frontend teammate first.

## Evaluation
- **Retrieval:** a gold set of hand-labelled queries -> expected evidence IDs; log recall@k and MRR. The BM25 numbers on the current
  gold sets are the baseline; every later change (price compression, hybrid search, chunking) is measured against it on the same sets.
  A team member reviews the labels before the baseline is fixed. Moving to chunk ids needs a mapping (a hit on any chunk of the expected
  item counts as a hit on the item) so the sets stay comparable.
- **Generation:** citation validity rate (cited IDs that exist in the retrieved set), share of claims with at least one citation, and
  correct "no evidence" behaviour on questions the bundle cannot answer.
- Results are written to a file on every run (snapshot, retriever, model tag, quantisation, `num_ctx`, budget, date).

## Order of work (commit after each step)
1. **`POST /ask` working on the real model.** Re-run on the Mac (`qwen3:4b-instruct`), then on the GPU box (`qwen3:8b`, Q4_K_M).
   Record `prompt_tokens`, `completion_tokens`, attempts, latency and any 502, labelled by model tag (D12).
2. **Context-length test** (below). Proposal only; the default stays 4096 until agreed with the benchmarking teammate.
3. **Gold-set baseline:** review the labels, fix the BM25 baseline (recall@k, MRR) and add the generation metrics on a fixed set of
   RAG test questions (shared with the benchmarking teammate).
4. **Price-row compression:** keep recent daily rows, summarise older ones (e.g. weekly) so more non-price evidence fits the budget.
   Measure against the baseline.
5. **Hybrid search:** local embeddings + numpy index per snapshot, BM25 and embedding scores combined (e.g. reciprocal rank fusion),
   used by `select_context`. Measure against the baseline; keep BM25-only selectable.
6. **Chunking** of the cut-off and long announcement documents + tests; gold sets mapped to chunk ids. Measure against the baseline.
Then: stance in the answer schema and the API changes (agree the shape first), with tests.

## Context-length test (proposal, GPU box; default unchanged)
**Why 4096 today:** our client sends `options.num_ctx` on every chat call, from `MIZAN_OLLAMA_NUM_CTX` (default 4096), so the limit is
our setting. Ollama's own default would also be 4k on a card with less than 24 GiB of VRAM (docs.ollama.com/context-length).
**What the models support:** Qwen3-8B supports 32,768 tokens natively (131,072 with YaRN, which the model card advises enabling only when
long contexts are needed); Ollama lists `qwen3:8b` (Q4_K_M, 5.2 GB) with a 40K window. `qwen3:4b-instruct` (2507) is listed with 256K.

**Expected memory (estimate, to be measured):** Qwen3-8B has 36 layers, 8 KV heads, head size 128 (its `config.json`), so an f16 KV cache
takes 2 x 36 x 8 x 128 x 2 bytes = 144 KiB per token:

| `num_ctx` | KV cache (f16) | KV cache (q8_0) | weights + f16 KV | Fits 10 GB? |
|---|---|---|---|---|
| 4096 | 0.56 GiB | 0.28 GiB | ~5.8 GB | yes |
| 8192 | 1.13 GiB | 0.56 GiB | ~6.4 GB | expected yes |
| 16384 | 2.25 GiB | 1.13 GiB | ~7.6 GB | expected yes, little headroom once compute buffers and the desktop are counted |
| 32768 | 4.5 GiB | 2.25 GiB | ~10 GB | f16 likely spills to CPU (slow); q8_0 might fit |

Add a few hundred MB of compute buffers; Windows and the display also use some VRAM. `q8_0` needs `OLLAMA_FLASH_ATTENTION=1` and
`OLLAMA_KV_CACHE_TYPE=q8_0` on the Ollama server (global to all models).

**Protocol** (no code change needed; both settings are environment variables):
- Runs: `num_ctx` 4096 (baseline), 8192, 16384 (and 32768 with a q8_0 cache only if 16384 fits). For each, set
  `MIZAN_OLLAMA_NUM_CTX` and `MIZAN_ASK_BUDGET_TOKENS` = `num_ctx` - 1024 (output cap) - about 600 (instructions and question), restart
  the API, and keep `MIZAN_OLLAMA_NUM_PREDICT` at 1024.
- Same fixed questions, tickers and as-of dates as step 3; one warm-up call per setting, then at least 3 runs per question.
- Record per run: `ollama ps` (must show `100% GPU`; a CPU/GPU split invalidates the latency numbers), VRAM from `/model/health`
  (`size_vram`) and peak from `nvidia-smi`, `prompt_tokens`, `completion_tokens`, `timings_ms.model`, `tokens_per_second`, attempts,
  502s, and the retrieval metrics of what was shown (more budget should mean more gold items shown).
- Prompt-processing time grows with `prompt_tokens` and is not exposed by `/ask` today (Ollama returns `prompt_eval_duration`; our
  `ChatResult` does not keep it). Either call Ollama's `/api/chat` directly for this test or add that field later (a small code change).
- Results go in `docs/model-benchmarks.md`, labelled by model tag, quantisation, KV cache type and `num_ctx`. The default is changed only
  after the team agrees, recorded as a decision.

## API
Answers are served from the snapshot and caches only (D11), from the shared backend on the GPU box (D21). `POST /ask`
(`{ticker, as_of, question}`) already exists and the Flutter app may already call it, so the recommended path is to extend its response
(for example with `stance`) rather than add a second route such as `POST /tickers/{ticker}/ask`. Agree the response shape with the
frontend teammate through `/docs`.

## Coordination
- The model-benchmarking teammate uses the same `LLM` interface and the fixed set of RAG test questions, so latency and quality are
  compared like-for-like, and owns the context-length test results in `docs/model-benchmarks.md`.
- Record the model and quantisation for every reported result. Switching models changes results, so pick one model for the faithfulness
  experiments and note it in `docs/decisions.md`.
- The chart teammate needs `GET /tickers/{ticker}/prices?start=&end=`. It exists and returns cached daily OHLCV rows for a date range
  (`docs/api.md`, endpoint 5), served from the GPU box (D21). Prices are cached only up to 2026-10-13 (D16).

## Open questions
- **OCR for image-only announcements (revisit D9).** 45 of 131 announcements (and two periodic reports) carry only their title; they are
  often material-information, board-meeting and dividend notices. OCR could run on the GPU box rather than the laptop that blocked it.
  Decide after the gold-set baseline shows how many misses come from these items.
