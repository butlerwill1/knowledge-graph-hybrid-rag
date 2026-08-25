# Knowledge Graph Hybrid RAG

This repository is a local-first knowledge engine. It ingests PDFs, UTF-8 text, OneNote notebooks and ChatGPT account exports; preserves the archive as portable Markdown; and combines lexical, vector and graph retrieval with evidence-grounded answers. The current v2 pipeline stages raw extraction in SQLite, applies explicit quality gates, and publishes only curated records into an isolated Neo4j v2 graph. The original direct-write v1 pipeline remains available temporarily for compatibility.

The implementation currently has two extraction paths:

- A deterministic spaCy path for named entities, sentence-level claims, and dependency-based relations.
- An optional OpenRouter LLM path for structured entities, standalone claims, semantic relations, reference resolution, and source-work separation.

This is still an MVP. Canonical entities, relation taxonomies, run accounting, review queues, retries, and deterministic local embeddings are implemented. OCR, fuzzy auto-merging, production semantic embeddings, a browser review UI, and generated answer synthesis remain future work.

## V2 Curated Process

```mermaid
flowchart TD
    Source["PDF or UTF-8 text"] --> Register["Register source checksum and graph space"]
    Register --> Parse["Parse pages and detect scans"]
    Parse -->|"fewer than 50 visible characters"| OCR["NEEDS_OCR - no extraction"]
    Parse --> Chunk["Stable page-scoped chunks"]
    Chunk --> Extractors["spaCy and optional OpenRouter extraction"]
    Extractors --> SQLite["SQLite raw candidates and per-call cost"]
    SQLite --> Evidence["Exact evidence and offset validation"]
    Evidence --> Resolve["Canonical entity and alias resolution"]
    Resolve --> Taxonomy["Controlled relation taxonomy mapping"]
    Taxonomy --> Context["World scope and assertion mode"]
    Context --> Verify["Rule gate and targeted optional LLM verifier"]
    Verify -->|"supported and confident"| Outbox["Transactional publication outbox"]
    Verify -->|"ambiguous"| Review["CLI/API review queue"]
    Verify -->|"unsupported"| Reject["Rejected with reason"]
    Review --> Outbox
    Outbox --> Neo4j["Neo4j schema_version 2 graph"]
```

SQLite is the authoritative store for pipeline state and review history. Neo4j is the curated read model. Raw candidates are never written directly to Neo4j.

## V1 Compatibility Process

```mermaid
flowchart TD
    Upload["PDF or text file"] --> API["POST /ingest/pdf"]
    API --> Raw["data/raw_pdfs"]
    API --> Parser["PDFParser<br/>PyMuPDF text extraction"]
    Parser --> Parsed["ParsedDocument<br/>pages and source metadata"]
    Parsed --> ParsedJSON["data/parsed/document-id.json"]
    Parsed --> Chunker["SectionAwareChunker<br/>target 1,200 characters"]
    Chunker --> Chunks["ChunkRecord list"]

    Chunks --> Spacy["DeterministicExtractor<br/>spaCy NER and dependency parsing"]
    Chunks --> LLM["LLMExtractor<br/>OpenRouter structured output"]
    Context["Previous and next chunk excerpts"] -. "reference context only" .-> LLM

    Spacy --> Records["Entities, claims, and graph edges"]
    LLM --> Validation["Reference resolution and vague-output validation"]
    Validation --> Records

    Records --> ExtractedJSON["data/extracted/document-id.json"]
    Records --> Graph["Neo4j or in-memory graph store"]
    Chunks --> Vector["data/vector_store.json<br/>hashed token vectors"]

    Question["POST /query"] --> VectorSearch["Vector chunk search"]
    Question --> EntitySearch["Graph entity search"]
    Vector --> VectorSearch
    Graph --> EntitySearch
    EntitySearch --> ClaimExpansion["Expand ABOUT claims"]
    VectorSearch --> Evidence["Ranked evidence"]
    ClaimExpansion --> Evidence
    Evidence --> Answer["GroundedAnswerService<br/>evidence-based draft response"]
```

The graph records currently form this shape:

```mermaid
flowchart LR
    Chunk["Chunk"] -->|MENTIONS| Entity["Entity"]
    Chunk -->|MAKES_CLAIM| Claim["Claim"]
    Claim -->|ABOUT| Entity
    Claim -->|FROM_WORK| Work["Entity representing a source work"]
    Entity -->|Dynamic semantic relation| Related["Entity"]
    Document["Document"] -. "document_id property" .-> Chunk
    Document -. "document_id property" .-> Entity
    Document -. "document_id property" .-> Claim
```

`Document` ownership is currently represented through `document_id` properties rather than explicit Neo4j relationships.

## Repository Map

| Path | Responsibility |
| --- | --- |
| [`app`](app/README.md) | Application package, configuration, and FastAPI composition. |
| [`app/api`](app/api/README.md) | HTTP routes for health, ingestion, and querying. |
| [`app/ingest`](app/ingest/README.md) | Parsing, chunking, and end-to-end ingestion orchestration. |
| [`app/ingest/onenote`](app/ingest/onenote) | Microsoft Graph extraction and portable OneNote Markdown archive generation. |
| [`app/ingest/chatgpt`](app/ingest/chatgpt) | Loss-preserving ChatGPT export conversion and SQLite FTS5 indexing. |
| [`app/vault`](app/vault) | Safe construction and auditing of the local Obsidian knowledge vault. |
| [`app/integrations/notion`](app/integrations/notion) | Idempotent Markdown-to-Notion synchronisation. |
| [`app/extract`](app/extract/README.md) | Deterministic and LLM-assisted graph extraction. |
| [`app/graph`](app/graph/README.md) | Graph-store interface, Neo4j adapter, and in-memory adapter. |
| [`app/retrieve`](app/retrieve/README.md) | File-backed vector search and graph-aware retrieval. |
| [`app/answer`](app/answer/README.md) | Evidence-to-response assembly. |
| [`app/models`](app/models/README.md) | Shared Pydantic records and API schemas. |
| [`app/eval`](app/eval/README.md) | Early evaluation helpers. |
| [`app/pipeline_v2`](app/pipeline_v2/README.md) | Durable staging, curation, review, and publication. |
| [`app/taxonomies`](app/taxonomies/README.md) | Versioned controlled relation profiles. |
| [`migrations`](migrations/README.md) | Alembic schema migrations for SQLite staging. |
| [`data`](data/README.md) | Local source files, generated JSON, vectors, test runs, and LLM usage logs. |
| [`tests`](tests/README.md) | Smoke and extraction-behaviour tests. |

## Requirements

- Python 3.12 or newer.
- Docker Desktop for the included Neo4j Compose service, or a separately managed Neo4j instance.
- The spaCy `en_core_web_sm` model.
- An OpenRouter API key only when LLM extraction is enabled.

## Setup

Create and activate a virtual environment:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m spacy download en_core_web_sm
```

Create the local configuration file:

```powershell
Copy-Item .env.example .env
```

Set `OPENROUTER_API_KEY` in `.env` if LLM extraction is required. To use only the deterministic extractor, set:

```dotenv
ENABLE_LLM_EXTRACTION=false
```

## Personal knowledge archive

The knowledge engine also supports personal archive ingestion without sending its source material to a hosted service:

- OneNote is exported through Microsoft Graph into Markdown, metadata and local assets.
- ChatGPT account exports become one loss-preserving Markdown record per conversation, with assets retained separately.
- A SQLite FTS5 index supports fast, explainable lexical retrieval over ChatGPT prompts and responses.
- The Obsidian vault builder places `ChatGPT` and each human-owned knowledge area at the vault root, while preserving user edits during refreshes.
- The Notion integration remains opt-in and defaults to a dry run.

```powershell
kg-ingest-onenote --output-dir knowledge
kg-ingest-chatgpt C:\path\to\chatgpt-export --output-dir knowledge\ChatGPT
kg-index-chatgpt build C:\path\to\chatgpt-export --silver-dir knowledge\ChatGPT --output knowledge\index\chatgpt.sqlite --overwrite
kg-vault build
kg-notion-sync C:\path\to\markdown
```

The legacy command names (`onenote-export`, `chatgpt-export`, `chatgpt-index`, `knowledge-vault` and `notion-upload`) remain available. See the [archive-ingestion guide](docs/ingestion/README.md), [ChatGPT index guide](docs/ingestion/chatgpt/chatgpt-index-guide.md), and [Notion integration guide](docs/integrations/notion.md) for details.

## Start Neo4j

The included Compose file starts Neo4j 5.26 with a persistent Docker volume:

```powershell
docker compose up -d
```

Open Neo4j Browser at [http://localhost:7474](http://localhost:7474) and connect with the credentials from `.env.example`:

```text
Username: neo4j
Password: knowledgegraph
Bolt URI: bolt://localhost:7687
```

If Neo4j Desktop is already running a DBMS on port `7687`, do not start the Compose service on the same port. Point `NEO4J_URI`, `NEO4J_USER`, and `NEO4J_PASSWORD` at the existing DBMS instead.

For an ephemeral graph during development, use:

```dotenv
GRAPH_BACKEND=in_memory
```

## Run the API

```powershell
python -m uvicorn app.main:app --reload
```

The API is available at `http://127.0.0.1:8000`, with generated OpenAPI documentation at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Returns a basic process health response. It does not currently probe Neo4j or OpenRouter. |
| `POST` | `/ingest/pdf` | Saves and ingests an uploaded PDF or text file. |
| `POST` | `/query` | Runs vector retrieval, entity lookup, claim expansion, and response assembly. |
| `POST` | `/v2/ingestion-runs` | Creates a durable run and optionally processes it synchronously. |
| `GET` | `/v2/ingestion-runs/{run_id}` | Returns stage, candidate, review, and cost totals. |
| `POST` | `/v2/ingestion-runs/{run_id}/retry` | Resumes the first incomplete stage. |
| `GET` | `/v2/review-items` | Lists open or resolved review items. |
| `POST` | `/v2/review-decisions` | Audits a review decision and republishes accepted data. |

`POST /ingest/pdf` now returns `Deprecation`, `Sunset`, and successor-version headers. It still uses the direct-write v1 path.

Create and process a v2 run:

```powershell
curl.exe -X POST http://127.0.0.1:8000/v2/ingestion-runs `
  -F "file=@C:\path\to\paper.pdf" `
  -F "graph_name=research" `
  -F "process=true" `
  -F "use_llm=true"
```

The equivalent local CLI commands are:

```powershell
kg-pipeline ingest C:\path\to\paper.pdf --graph research --process
kg-pipeline run <run-id>
kg-pipeline worker --once
kg-pipeline review-list --run-id <run-id>
kg-pipeline retry <run-id>
kg-pipeline publish <run-id>
```

Ingest a PDF:

```powershell
curl.exe -X POST http://127.0.0.1:8000/ingest/pdf `
  -F "file=@C:\path\to\paper.pdf"
```

Run a query:

```powershell
$body = @{
    question = "What are the limitations of generative agents?"
    top_k = 5
} | ConvertTo-Json

Invoke-RestMethod `
    -Method Post `
    -Uri http://127.0.0.1:8000/query `
    -ContentType "application/json" `
    -Body $body
```

## Extraction Behaviour

### Deterministic extraction

The deterministic extractor always runs. It uses `en_core_web_sm` to:

- Create entities from selected spaCy NER labels.
- Create claims from sufficiently long sentences containing assertion verbs.
- Link claims to entities in the same sentence with `ABOUT`.
- Create entity-to-entity relations from selected dependency-path verbs, falling back to `CO_OCCURS_WITH`.

These records have `extractor="spacy"` and fixed confidence values defined in the extractor.

### LLM extraction

The LLM extractor runs only when `ENABLE_LLM_EXTRACTION=true` and an API key is available. It:

- Sends the current chunk through OpenAI-compatible chat completions on OpenRouter.
- Requests a strict JSON schema and validates it with Pydantic.
- Supplies bounded excerpts from adjacent chunks for reference resolution only.
- Stores a reusable `canonical_name` and the original local wording in `mention_text`.
- Separates direct claim subjects, mentioned entities, and source works.
- Uses `ABOUT` for direct subjects and `FROM_WORK` for document context.
- Rejects unresolved entity names, non-standalone claims, invalid references, and malformed relations.
- Logs token usage, actual provider cost when returned, model, response ID, and validation counts per chunk.

The v1 output is not globally canonicalised. V2 separates source mentions from `CanonicalEntity` records, automatically links exact canonical names and aliases with compatible types, and sends ambiguous type conflicts to review. Fuzzy matches are not auto-merged.

## Storage

| Data | Location | Notes |
| --- | --- | --- |
| Uploaded files | `data/raw_pdfs` | PDFs are ignored by Git. Despite the folder name, the parser also accepts `.txt`. |
| Parsed pages | `data/parsed/<document-id>.json` | Document metadata and page text. |
| Extracted records | `data/extracted/<document-id>.json` | Combined deterministic and LLM chunks, entities, claims, and edges. |
| Chunk vectors | `data/vector_store.json` | File-backed 256-dimensional hashed token vectors. This is not an external vector database. |
| LLM usage | `data/llm_usage.jsonl` | One provider usage and cost row per successful LLM chunk call. |
| V2 staging | `data/pipeline.db` | Authoritative runs, source versions, chunks, candidates, decisions, outbox events, and per-call USD costs. |
| Manual LLM runs | `data/llm_test_runs` | Experimental outputs; these are not imported into Neo4j automatically. |
| Graph data | Neo4j data directory or Docker `neo4j_data` volume | Not stored in this repository when Neo4j is used. |

All JSON and JSONL output is ignored by Git. The data remains local unless deliberately exported elsewhere.

The v2 Neo4j model uses `GraphSpace`, `SourceDocument`, `SourceVersion`, `SourceSegment`, `SourceChunk`, `EvidenceSpan`, `CanonicalEntity`, `Claim`, `Assertion`, `RelationType`, `Context`, and `ExtractionRun`. V1 labels are left untouched. Every v2 node carries `schema_version: 2`, and graph-owned records carry `graph_id`.

Visualise curated assertions in Neo4j Browser:

```cypher
MATCH p=(s:CanonicalEntity)<-[:SUBJECT]-(a:Assertion)-[:OBJECT]->(o:CanonicalEntity)
MATCH (a)-[:USES_RELATION]->(r:RelationType)
RETURN p, r
LIMIT 75;
```

Inspect claims with evidence and semantic context:

```cypher
MATCH (c:Claim {schema_version: 2})-[:EVIDENCED_BY]->(e:EvidenceSpan),
      (c)-[:IN_CONTEXT]->(x:Context)
RETURN c.text, e.text, e.page, x.world_scope, x.assertion_mode, c.verification
LIMIT 100;
```

## Useful Cypher Queries

Count records by node label:

```cypher
MATCH (n)
RETURN labels(n) AS labels, count(*) AS total
ORDER BY total DESC;
```

Inspect recent entities and their source wording:

```cypher
MATCH (e:Entity)
RETURN e.canonical_name, e.mention_text, e.label, e.extractor,
       e.document_id, e.page, e.confidence
ORDER BY e.page, e.canonical_name
LIMIT 100;
```

Visualise claims and their direct subjects:

```cypher
MATCH p=(c:Claim)-[:ABOUT]->(e:Entity)
RETURN p
LIMIT 75;
```

Compare source-work context with direct subject links:

```cypher
MATCH (c:Claim)-[r:ABOUT|FROM_WORK]->(e:Entity)
RETURN type(r) AS relationship, e.canonical_name, c.text,
       c.page, c.extractor
ORDER BY c.page
LIMIT 100;
```

Find duplicate canonical names that still need global canonicalisation:

```cypher
MATCH (e:Entity)
WITH toLower(e.canonical_name) AS name, collect(e) AS entities
WHERE size(entities) > 1
RETURN name, size(entities) AS duplicates,
       [e IN entities | e.id] AS entity_ids
ORDER BY duplicates DESC;
```

## Configuration

| Variable | Purpose |
| --- | --- |
| `RAW_DATA_DIR` | Uploaded source-file directory. |
| `PARSED_DATA_DIR` | Parsed-document JSON directory. |
| `EXTRACTED_DATA_DIR` | Extracted graph-record JSON directory. |
| `VECTOR_STORE_PATH` | File-backed vector-store path. |
| `GRAPH_BACKEND` | `neo4j` or `in_memory`. |
| `NEO4J_URI` | Neo4j Bolt connection URI. |
| `NEO4J_USER` | Neo4j username. |
| `NEO4J_PASSWORD` | Neo4j password. |
| `ENABLE_LLM_EXTRACTION` | Enables LLM extraction when an API key is also present. |
| `OPENROUTER_API_KEY` | OpenRouter credential. `LLM_API_KEY` and `OPENAI_API_KEY` are also accepted. |
| `LLM_BASE_URL` | OpenAI-compatible API base URL. |
| `LLM_MODEL` | Provider model identifier. |
| `LLM_EXTRACTION_MAX_CHUNKS` | Maximum chunks sent to the LLM for one ingestion. |
| `LLM_ADJACENT_CONTEXT_CHARS` | Characters taken from each adjacent chunk for reference resolution. |
| `LLM_USAGE_LOG_PATH` | Per-call JSONL usage log. |
| `LLM_INPUT_COST_PER_MILLION` | Optional local input-cost estimate. |
| `LLM_OUTPUT_COST_PER_MILLION` | Optional local output-cost estimate. |
| `LLM_COST_CURRENCY` | Currency label for local estimates. Actual OpenRouter cost is copied from its response. |
| `OPENROUTER_HTTP_REFERER` | Optional application URL sent to OpenRouter as `HTTP-Referer`. |
| `OPENROUTER_TITLE` | Optional application title sent to OpenRouter. |
| `PIPELINE_DATABASE_URL` | SQLAlchemy URL for authoritative v2 staging; defaults to `sqlite:///data/pipeline.db`. |
| `V2_DEFAULT_GRAPH` | Default logical graph-space name. |
| `V2_TAXONOMY_PROFILES` | Comma-separated controlled relation profiles. |
| `V2_SCAN_TEXT_THRESHOLD` | Non-whitespace characters below which a PDF page is marked `NEEDS_OCR`. |
| `V2_AUTO_PUBLISH_CONFIDENCE` | Minimum confidence for automatic publication. |
| `ENABLE_LLM_VERIFICATION` | Enables the targeted second-pass semantic verifier. |
| `LLM_VERIFIER_MODEL` | Optional model used only for semantic verification. |
| `LLM_REQUEST_TIMEOUT_SECONDS` | Provider request timeout. |
| `LLM_MAX_ATTEMPTS` | Maximum provider attempts with backoff. |

## Tests

```powershell
python -m pytest -q
```

The suite covers v1 retrieval/extraction behaviour plus v2 taxonomy mapping, type guards, exact evidence offsets, SQLite staging, quarantine, idempotent stage resume, publication, and deterministic embeddings.

## Current Limitations

- PDF parsing uses the embedded text layer only. V2 detects likely scanned pages and marks them `NEEDS_OCR`, but does not run OCR yet.
- Chunking is paragraph-oriented but long PDF text blocks can still produce chunks larger than the nominal target.
- V2 exact name/alias resolution is global within a graph space, but fuzzy candidates require review and no embedding-based resolver is implemented yet.
- Provider calls have bounded timeout/retry behaviour and per-chunk checkpoints, but there is no distributed queue; the worker uses local SQLite leases.
- Vector search is a hashed bag-of-words baseline, not a semantic embedding model or dedicated vector database.
- Entity graph search is substring-based; v2 searches aliases, but neither v1 nor v2 uses entity embeddings.
- `GroundedAnswerService` assembles an evidence-based draft string; it does not yet call an answer-generation model.
- Experimental JSON files in `data/llm_test_runs` are not imported into Neo4j automatically.
- Evaluation currently measures only the unsupported-answer rate.
