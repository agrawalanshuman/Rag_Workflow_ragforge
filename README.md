# ragforge

Upload a document once, then ask questions about it. ragforge runs parsing, chunking and embedding in a background worker. Each answer includes numbered citations to the retrieved chunks and timings for each stage. Each API key grants access to one tenant's documents.

## Quickstart

From this directory, start the three services with Docker Compose v2.24 or newer. The default uses deterministic offline providers. The first build needs access to image and package registries. The shell examples use Bash, curl and jq.

```bash
docker compose up --build -d
docker compose ps
BASE_URL="http://127.0.0.1:${RAGFORGE_PORT:-8000}"
curl -fsS "$BASE_URL/readyz"
API_KEY=$(docker compose exec -T api ragforge create-key)
```

Compose starts PostgreSQL 16 with pgvector, applies Alembic migrations, starts the FastAPI server and launches the worker. The API listens on host loopback port 8000 by default. To choose another host port, export `RAGFORGE_PORT` before startup. The administrative CLI prints the tenant UUID to stderr and returns the new key on stdout. Keep the key in a secret store. To issue another key for an existing tenant, pass its UUID with `ragforge create-key --tenant UUID`.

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

List the current tenant's documents, then remove the sample and its chunks if desired. Deletion returns HTTP 204.

```bash
curl -fsS -H "Authorization: Bearer $API_KEY" \
    "$BASE_URL/v1/documents?limit=20&offset=0" | jq .
curl -fsS -X DELETE -H "Authorization: Bearer $API_KEY" "$BASE_URL/v1/documents/$DOC_ID"
```

Uploads are limited to 50 MiB by default. Unsupported file extensions return 415 and oversized uploads return 413. A malformed document accepted for background processing exposes its failure through `status` and `error`. Invalid keys return 401. Rate-limited requests return 429 with a `Retry-After` header. Interactive API documentation is available at `/docs`.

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

## Providers and configuration

Copy `.env.example` to `.env` to customize the service. Process environment variables take precedence when running Python directly. Compose supplies its own database socket URL and shared storage mount. Register tenant provider keys through the authenticated API described below. [Configuration reference](.env.example)

| Setting | Choices and defaults |
| --- | --- |
| `EMBEDDING_PROVIDER` | `openai`, `local` or `fake`. Package default is OpenAI with `text-embedding-3-small`. Compose defaults to `fake`. |
| `LLM_PROVIDER` | `openai`, `anthropic` or `fake`. Package default is OpenAI with `gpt-4o-mini`. Compose defaults to `fake`. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | Supply the key for each hosted provider selected. Hosted embeddings receive chunk text and questions. Hosted generation receives the question and source excerpts. |
| `LOCAL_EMBEDDING_MODEL` | Defaults to `sentence-transformers/all-MiniLM-L6-v2`. Local inference downloads weights on first use. |
| `RERANK_ENABLED` | Defaults to `false`. With `true`, the cross-encoder scores the fused shortlist before generation. |
| `CHUNK_TOKENS`, `CHUNK_OVERLAP`, `EMBEDDING_BATCH_SIZE` | Defaults are 512 approximate tokens, 64 tokens of overlap and 32 chunks per embedding request. |
| `UPLOADS_PER_MINUTE`, `QUERIES_PER_MINUTE` | Per-tenant burst capacity and refill rate. Defaults are 30 uploads and 120 queries per minute. |

For hosted models, register each tenant’s credential using the provider-key API described below. For local embeddings or reranking, add `RAGFORGE_EXTRAS=[local]` to `.env`, select `EMBEDDING_PROVIDER=local` or `RERANK_ENABLED=true`, and rebuild with `docker compose up --build -d`. The local extra includes PyTorch and needs additional build time and disk space. The fake generator selects a matching sentence and cites it. A hosted LLM supports more natural answers.

After changing embedding models, run the administrative reindex command. It updates existing vectors in batches and preserves chunk IDs. Rerun an interrupted reindex to resume. Specify `--tenant UUID` to restrict the operation to one tenant.

```bash
docker compose exec -T api ragforge reindex
```

## Monitoring

```bash
curl -fsS "$BASE_URL/healthz"
curl -fsS "$BASE_URL/readyz"
curl -fsS "$BASE_URL/metrics"
docker compose logs --tail=50 api worker
```

`/healthz` checks the API process. `/readyz` checks database access and the jobs table. Scrape `api:8000/metrics` for `ragforge_queue_depth` and `ragforge_query_latency_seconds`. Scrape `worker:9101/metrics` on the Compose network for `ragforge_ingestion_duration_seconds`. Histograms live in the process handling the operation. JSON logs include request and document IDs where available.

## Development and evaluation

For a host development install, use Linux, Python 3.12, a current stable Rust toolchain, a C toolchain, and Docker. A normal build needs package registry access. Tests use offline provider fixtures.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
rustup component add rustfmt clippy
make install
make test
```

`make test` runs Ruff, strict mypy, Cargo formatting, Clippy with warnings as errors, Rust tests, the maturin extension build and pytest. With no exported `DATABASE_URL`, the test runner starts a disposable pgvector database and removes it on exit. If you supply `DATABASE_URL`, point it to a **dedicated test database** with permission to install pgvector and run migrations. Run the hosted API locally with `alembic upgrade head`, `uvicorn ragforge.api.app:app` and a separate `python -m ragforge.ingestion.worker` process using the same database and storage settings.

Run the retrieval evaluation against the running Compose database. It ingests the bundled original corpus into a temporary tenant, rolls back the database transaction, and removes temporary files. It reports mean document recall@5 and mean reciprocal rank for eight labeled questions. This evaluates retrieval independently of answer generation.

```bash
docker compose exec -T api python evals/evaluate.py
```

For a host install, run `python evals/evaluate.py` with `DATABASE_URL` pointing to a migrated database. The evaluator defaults to fake embeddings and honors an explicitly selected provider. To shut down the local deployment, use `docker compose down`. Compose keeps the documents and database in named volumes.

## Deployment boundaries

The Compose configuration is a single-host deployment with a Unix-socket database and shared local files. Restrict access to those volumes, the Docker socket and administrative CLI. Terminate HTTPS at your ingress before exposing the service externally. Use a shared rate limiter for multiple API processes. Plan coordinated backups of the database and raw document volume.

PDF extraction requires a text layer. DOCX, HTML and Markdown preserve recognized headings. TXT and CSV use UTF-8 text. Exact vector search and process-local limits suit moderate per-tenant collections. Citation checks validate cited source numbers. Evaluating whether retrieved text supports each generated claim still requires answer-quality testing. [Design decisions and limits](DECISIONS.md)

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
