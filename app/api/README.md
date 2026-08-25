# API

This package exposes the service through FastAPI. `routes.py` defines all current endpoints and accesses application services through `request.app.state`.

## Endpoints

| Method | Path | Behaviour |
| --- | --- | --- |
| `GET` | `/health` | Returns `{"status": "ok"}`. It does not probe downstream dependencies. |
| `POST` | `/ingest/pdf` | Saves the uploaded file into `RAW_DATA_DIR`, then runs the synchronous ingestion pipeline. |
| `POST` | `/query` | Validates a `QueryRequest`, retrieves evidence, and returns a `QueryResponse`. |
| `POST` | `/v2/ingestion-runs` | Creates a staged run and optionally processes it immediately. |
| `GET` | `/v2/ingestion-runs/{run_id}` | Returns progress, counts, review totals, and cost. |
| `POST` | `/v2/ingestion-runs/{run_id}/retry` | Resumes an incomplete run. |
| `GET` | `/v2/review-items` | Lists quarantined candidates. |
| `POST` | `/v2/review-decisions` | Applies an audited review action and republishes accepted records. |

Although the route is called `/ingest/pdf`, the parser behind it also accepts `.txt` files. Other extensions raise a validation error from the parser.

## Request Flow

`POST /ingest/pdf` performs potentially expensive parsing, spaCy processing, LLM calls, JSON writes, graph writes, and vector writes in one request. There is no job queue or progress endpoint yet, so large documents and provider delays can keep the request open for a long time.

`POST /query` is synchronous. It combines local vector search and graph expansion before passing evidence to the answer service.

`POST /ingest/pdf` is deprecated and returns deprecation/sunset headers. V2 records source and run state in SQLite before graph publication. `process=false` queues work for `kg-pipeline worker`; `process=true` is the local synchronous default.

## Adding Routes

Add transport-level validation and HTTP error handling here. Put reusable domain logic in the appropriate application package and register its service in `app/main.py` when shared state is required.
