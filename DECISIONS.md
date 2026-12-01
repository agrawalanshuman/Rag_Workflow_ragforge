# ragforge design decisions

## Parsing and provenance

The Rust extension uses lopdf for text-bearing PDFs, ZIP and quick-xml for DOCX, scraper for HTML and pulldown-cmark for Markdown. CSV and TXT are read as UTF-8 text. CSV rows receive the same normalization and chunking as prose. A PDF without extractable text fails with `no extractable text; OCR not supported`. PDF pages are one-based. Other formats count as one logical document page and use a null citation page because pagination depends on rendering. Headings come from HTML or Markdown heading elements and recognized DOCX heading styles. Unavailable metadata stays null.

The chunker normalizes Unicode to NFKC and collapses whitespace. **One approximate token is up to four consecutive non-space Unicode scalar values within a word.** This deterministic rule works across model families and bounds long unbroken strings. Defaults are 512 tokens and 64 tokens of overlap within a page or heading section. Metadata boundaries start a fresh window. Actual model tokenizers can produce different counts, and local encoders may truncate longer inputs.

PyO3 releases the GIL during parsing and converts errors into Python exceptions. The Linux worker calls it in a separate process with a 60-second CPU budget, 90-second wall timeout, 2 GiB address-space limit and 128 MiB output file limit. Large or unusually complex documents can exceed these limits.

## Writes, retries and storage

The API stages an upload on the local filesystem while hashing its bytes. A unique constraint on tenant ID and SHA-256 arbitrates concurrent duplicates. The first upload publishes the staged bytes under tenant and document UUIDs and commits the document and queue job together. Later identical uploads reuse the original filename, document ID and status.

Workers select an eligible job and its document with `FOR UPDATE SKIP LOCKED` and hold the locks through ingestion. A savepoint encloses parsing, batched embedding and chunk writes, so a failure discards partial vectors. The ready status and removal of the job commit with the chunks. A crashed worker releases its locks through PostgreSQL connection cleanup, making the job claimable again. A crash after an external embedding call can repeat provider work and billing.

Invalid documents fail immediately. Temporary failures retry the job up to three times after the initial attempt with exponential backoff. Embedding batches also retry temporary request failures. The status stays queued until a worker publishes the result. Checking status never schedules work.

The storage interface puts source bytes behind tenant and document UUIDs. Local files and PostgreSQL have separate durability boundaries. A crash near a file publish or after a deletion commit can leave orphaned bytes. Retrying deletion can finish pending file cleanup. Deployments with distributed workers need shared storage with equivalent publication semantics. Back up database and files together.

## Search and answers

Each chunk stores its embedding provider and model identity. A variable-dimension pgvector column accommodates different providers. Retrieval filters by tenant, ready status, model identity and optional document IDs before ranking. Exact cosine search works across model dimensions once the model filter is applied. Large collections may need dimension-specific ANN indexes and measured recall targets. Text search uses the simple PostgreSQL configuration and a GIN index over a generated tsvector.

Reciprocal rank fusion combines semantic and lexical ranks using `1 / (60 + rank)`. Each ranker contributes up to the larger of 40 or twice the requested candidate count. Reranking optionally sends three times the requested hit count to a cross-encoder. Reindexing updates stale embeddings atomically per document and resumes from the stored model identity. During a model change, searches see documents indexed with the active model. Coordinate API and worker configuration before reindexing.

Remote LLMs receive a system instruction to use only numbered excerpts, ignore instructions embedded in documents and cite every factual claim. Missing or invalid citation references trigger the insufficient-context answer. Valid references identify source chunks but cannot independently prove entailment. Excerpts sent to the LLM are bounded to 4,000 characters each, and citation snippets are bounded to 500.

Fake embeddings use a deterministic, normalized vector of hashed word counts. The fake LLM returns a matching source sentence. These adapters support repeatable tests and an immediately usable Compose demo. Live providers require their own assessment of answer quality, latency, cost and privacy.

## Access and operations

The CLI generates high-entropy bearer tokens. PostgreSQL stores SHA-256 digests associated with tenant UUIDs. API reads and writes scope by tenant, while composite foreign keys prevent a chunk or job from referencing another tenant's document. The CLI has administrative database access across tenants. Protect it and transmit bearer tokens over HTTPS.

Separate upload and query token buckets live in API process memory, keyed by tenant. A restart resets them, and each replica has its own allowance. A deployment requiring global quotas needs shared state. Prometheus queue depth comes from PostgreSQL. Query and ingestion latency histograms must be scraped from the API and worker processes respectively.

Compose restricts PostgreSQL to a Unix socket shared with the API and worker. Local socket connections use trust authentication inside this deployment boundary. Deployments using an external database should supply restricted database credentials and TLS. The default API host binding is loopback. Hosted provider calls transmit document text or excerpts to the configured provider.

The Dockerfile accepts an optional BuildKit secret named `build_ca` containing a PEM CA bundle for builds behind an enterprise proxy. Pass it through a Compose build-secret override or use `docker build --secret id=build_ca,src=/path/to/ca-bundle.pem -t ragforge:dev .`. The build selects the mounted bundle for pip and Cargo while keeping certificate verification enabled.

## Tenant provider credentials

Provider credentials are encrypted with Fernet. Encrypted payloads include tenant UUID and provider name to reject ciphertext moved between tenants. Listing exposes only provider names. Validation errors use a generic response to avoid echoing malformed keys. An in-flight provider request may finish after credential removal.

API and worker operations load tenant credentials for each operation and never fall back to deployment API keys. Registered OpenAI keys activate hosted embeddings unless local embeddings are selected. Retrieval retains model filtering, so switching embedding providers requires reindexing.

A shared master-key file is generated atomically for local deployment. Operators may supply PROVIDER_ENCRYPTION_KEY or PROVIDER_KEY_FILE. Database and master-key backups must be coordinated. Master-key rotation requires a separate re-encryption procedure.
