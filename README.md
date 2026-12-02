# ragforge

**Upload documents. Ask questions. Get cited answers.**

A multi-tenant RAG API built with FastAPI, Rust and PostgreSQL. Uploading a file automatically schedules parsing, chunking, embedding and indexing in the background. Hybrid retrieval combines vector similarity and full-text search.

- PDF, DOCX, TXT, Markdown, HTML and CSV ingestion
- Tenant-owned OpenAI and Anthropic credentials, encrypted at rest
- Local and deterministic offline providers
- Cited answers, document filters and per-stage timings
- Durable PostgreSQL job queue, request logs and Prometheus metrics

[Quickstart](#quickstart) · [Bring your own key](#bring-your-own-provider-key) · [Operations](docs/operations.md) · [Design decisions](DECISIONS.md)

## Quickstart

From this directory, start the three services with Docker Compose v2.24 or newer. The default uses deterministic offline providers. The first build needs access to image and package registries. The shell examples use Bash, curl and jq.

```bash
docker compose up --build -d --wait
docker compose ps
BASE_URL="http://127.0.0.1:${RAGFORGE_PORT:-8000}"
curl -fsS "$BASE_URL/readyz"
API_KEY=$(docker compose exec -T api ragforge create-key)
```

Compose starts PostgreSQL 16 with pgvector, applies Alembic migrations, starts the FastAPI server and launches the worker. The API listens on host loopback port 8000 by default. To choose another host port, export `RAGFORGE_PORT` before startup. The administrative CLI prints the tenant UUID to stderr and returns the new key on stdout. Keep the key in a secret store. To issue another key for an existing tenant, pass its UUID with `ragforge create-key --tenant UUID`.

For hosted inference, register your provider key below before uploading. The default demo works immediately with offline providers.

Upload the included seed library document. The API returns HTTP 202 and a document ID. Replace the example path with a text-bearing PDF, DOCX, TXT, MD, HTML or CSV file to index your own material.

```bash
DOC_ID=$(curl -fsS "$BASE_URL/v1/documents" \
    -H "Authorization: Bearer $API_KEY" \
    -F 'file=@evals/corpus/seed-library.md' | jq -er .id)
```

Read status while the worker processes the upload. Polling is optional. Repeating the upload under the same tenant returns the same ID.

```bash
for attempt in {1..120}; do
    document=$(curl -fsS -H "Authorization: Bearer $API_KEY" "$BASE_URL/v1/documents/$DOC_ID") || break
    status=$(jq -r .status <<<"$document")
    case "$status" in
        ready|failed) jq . <<<"$document"; break ;;
    esac
    sleep 1
done
```

Ask about the document once it is ready. Omit `document_ids` to search the tenant's full collection. `top_k` defaults to 5 and accepts 1–20.

```bash
curl -fsS "$BASE_URL/v1/query" \
    -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg id "$DOC_ID" '{question: "When do borrowers return harvested seeds?", top_k: 5, document_ids: [$id]}')" | jq .
```

Look for **October** in the answer and a citation to `seed-library.md`. Each citation has a source number, document ID, filename, nullable page, chunk ID and snippet. `latency_ms` reports embedding, retrieval, reranking, generation and total time. An insufficient-context response has an empty citation list.

List documents or delete the sample when finished. Deletion returns HTTP 204.

```bash
curl -fsS -H "Authorization: Bearer $API_KEY" \
    "$BASE_URL/v1/documents?limit=20&offset=0" | jq .
curl -fsS -X DELETE -H "Authorization: Bearer $API_KEY" "$BASE_URL/v1/documents/$DOC_ID"
```

Uploads are limited to 50 MiB by default. Unsupported file extensions return 415 and oversized uploads return 413. A malformed document accepted for background processing exposes its failure through `status` and `error`. Invalid keys return 401. Rate-limited requests return 429 with a `Retry-After` header. Interactive API documentation is available at `/docs`.

## Bring your own provider key

Each tenant registers its own OpenAI or Anthropic credential using its ragforge bearer token. Credentials are encrypted in PostgreSQL. Listing returns provider names.

```bash
read -rs -p 'Your OpenAI API key ' PROVIDER_KEY
printf '\n'
printf '%s' "$PROVIDER_KEY" | jq -Rs '{api_key: .}' | \
    curl -fsS -X PUT "$BASE_URL/v1/provider-keys/openai" \
    -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' --data-binary @-
unset PROVIDER_KEY
curl -fsS -H "Authorization: Bearer $API_KEY" "$BASE_URL/v1/provider-keys"
```

Use `/v1/provider-keys/anthropic` for Anthropic. Repeat PUT to replace a key. DELETE the same URL to remove it. A registered OpenAI key activates hosted embeddings and generation, including in the Compose demo. With both keys registered, `LLM_PROVIDER=anthropic` selects Anthropic generation. An Anthropic-only tenant uses Anthropic generation with configured local or fake embeddings. With `EMBEDDING_PROVIDER=openai`, each tenant must register an OpenAI key before uploading or querying.

Register credentials before uploading. Reindex existing documents after changing embedding providers. API and worker operations resolve each tenant's credentials. Deployment environment API keys apply to standalone evaluation.

The shared document volume contains an automatically generated private encryption key at `/data/documents/.secrets/provider.key`. Back up that file with PostgreSQL. For managed deployments, supply the same `PROVIDER_ENCRYPTION_KEY` Fernet key to API and worker, or mount a key file and set `PROVIDER_KEY_FILE`. Changing the master key requires re-encrypting existing credentials. Use HTTPS for credential registration.

## Architecture

```mermaid
flowchart LR
    Client -->|Upload or query with bearer key| API[FastAPI]
    API -->|Raw upload| FS[(Local files)]
    API -->|Create document and job| DB[(PostgreSQL 16 + pgvector)]
    DB -->|Claim job with SKIP LOCKED| W[Worker]
    FS --> R[Rust ragcore parser and chunker]
    W --> R
    R -->|Text and metadata| W
    W -->|Batch embed| E[Embedding provider]
    W -->|Commit chunks and ready status| DB
    API -->|Embed question| E
    DB -->|Cosine and text ranks| API
    API -->|Fused excerpts, optionally reranked| L[Answer provider]
    L -->|Answer with numbered citations| API
```

## Repository guide

```text
crates/ragcore/        Rust parsers, normalization and chunking
src/ragforge/
  api/                HTTP routes and request schemas
  core/               Configuration, auth, storage, keys and telemetry
  db/                 Models, sessions and Alembic migrations
  ingestion/          Parsing subprocess, worker and reindexing
  providers/          Embedding and answer adapters
  retrieval/          Hybrid search and optional reranking
tests/                Unit, integration and end-to-end coverage
evals/                Original sample corpus and retrieval evaluation
docs/                 Configuration and operational guidance
```

## Development

Use Python 3.12, stable Rust, a C toolchain and Docker on Linux.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
rustup component add rustfmt clippy
make install
make test
```

`make format` formats Python and Rust. `make test` checks formatting, lint, strict types and both test suites. It starts a disposable PostgreSQL database when `DATABASE_URL` is unset. Supply a dedicated test database if setting it yourself.

For model configuration, evaluation, metrics and backups, see the [operations guide](docs/operations.md). Parsing limits, concurrency behavior and deployment tradeoffs are recorded in [DECISIONS.md](DECISIONS.md).
