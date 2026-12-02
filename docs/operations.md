# Running ragforge

Configuration, monitoring, development and deployment guidance. Run commands from the repository root.

## Providers and configuration

Copy `.env.example` to `.env` to customize the service. Process environment variables take precedence when running Python directly. Compose supplies its own database socket URL and shared storage mount. Register tenant provider keys through the authenticated API in the [README](../README.md#bring-your-own-provider-key). [Configuration reference](../.env.example)

| Setting | Choices and defaults |
| --- | --- |
| `EMBEDDING_PROVIDER` | `openai`, `local` or `fake`. Package default is OpenAI with `text-embedding-3-small`. Compose defaults to `fake`. |
| `LLM_PROVIDER` | `openai`, `anthropic` or `fake`. Package default is OpenAI with `gpt-4o-mini`. Compose defaults to `fake`. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | Standalone evaluation credentials. API traffic uses each tenant’s registered credentials. Hosted embeddings receive chunk text and questions. Hosted generation receives the question and source excerpts. |
| `LOCAL_EMBEDDING_MODEL` | Defaults to `sentence-transformers/all-MiniLM-L6-v2`. Local inference downloads weights on first use. |
| `RERANK_ENABLED` | Defaults to `false`. With `true`, the cross-encoder scores the fused shortlist before generation. |
| `CHUNK_TOKENS`, `CHUNK_OVERLAP`, `EMBEDDING_BATCH_SIZE` | Defaults are 512 approximate tokens, 64 tokens of overlap and 32 chunks per embedding request. |
| `UPLOADS_PER_MINUTE`, `QUERIES_PER_MINUTE` | Per-tenant burst capacity and refill rate. Defaults are 30 uploads and 120 queries per minute. |

For hosted models, register each tenant’s credential using the provider-key API in the [README](../README.md#bring-your-own-provider-key). For local embeddings or reranking, add `RAGFORGE_EXTRAS=[local]` to `.env`, select `EMBEDDING_PROVIDER=local` or `RERANK_ENABLED=true`, and rebuild with `docker compose up --build -d`. The local extra includes PyTorch and needs additional build time and disk space. The fake generator selects a matching sentence and cites it. A hosted LLM supports more natural answers.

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

PDF extraction requires a text layer. DOCX, HTML and Markdown preserve recognized headings. TXT and CSV use UTF-8 text. Exact vector search and process-local limits suit moderate per-tenant collections. Citation checks validate cited source numbers. Evaluating whether retrieved text supports each generated claim still requires answer-quality testing. [Design decisions and limits](../DECISIONS.md)
