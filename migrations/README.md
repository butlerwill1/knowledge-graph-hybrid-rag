# Staging Migrations

Alembic manages the SQLAlchemy v2 staging schema. The initial revision creates graph spaces, source versions/segments/chunks, ingestion runs and attempts, LLM calls, raw candidates, canonical entities, review decisions, and outbox events.

Apply migrations from the repository root:

```powershell
alembic upgrade head
```

Create a reviewed migration after changing `app/pipeline_v2/orm.py`:

```powershell
alembic revision --autogenerate -m "describe change"
```
