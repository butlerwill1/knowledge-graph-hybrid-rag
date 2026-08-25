# V2 Curation Pipeline

This package owns the durable route from source files to the curated Neo4j v2 read model.

| Module | Responsibility |
| --- | --- |
| `adapters.py` | PDF/text parsing, scan detection, and deterministic page-scoped chunks. |
| `db.py` | SQLAlchemy engine, SQLite WAL configuration, and transaction scopes. |
| `orm.py` | Staging, canonical entity, review, accounting, and outbox tables. |
| `repository.py` | Run leases/status, stage attempts, review queries, and decisions. |
| `quality.py` | Exact evidence matching, source offsets, context classification, and rule verification. |
| `taxonomy.py` | Pydantic-validated YAML taxonomy loading and endpoint checks. |
| `verifier.py` | Optional targeted OpenRouter semantic verifier. |
| `service.py` | Resumable stage orchestration and curated graph payload projection. |
| `cli.py` | Local worker, run inspection, retry, review, and publication commands. |

Candidates begin as `RAW`. Evidence failures become `REJECTED`; ambiguity becomes `QUARANTINED`; supported high-confidence records become `ACCEPTED`; successful outbox publication changes accepted rows to `PUBLISHED`.

Entity resolution auto-links exact canonical names or aliases only when types agree. New explicit mentions create canonical entities; compatible fuzzy matches are ranked into `resolution_candidates` for reviewers but are never auto-merged.

Source provenance and semantic context are independent. Provenance identifies the document version, page, chunk, and exact span. Context describes `world_scope` (`REAL_WORLD`, `SIMULATION`, `HYPOTHETICAL`, `FICTIONAL`, or `UNKNOWN`) and `assertion_mode` (`AUTHOR_ASSERTION`, `REPORTED_RESULT`, `QUOTED_SPEECH`, `EXAMPLE`, or `INSTRUCTION`).

Run schema migrations with:

```powershell
alembic upgrade head
```

The app also calls `create_all` for a zero-setup local database. Deployments should use Alembic so schema versions remain explicit.
