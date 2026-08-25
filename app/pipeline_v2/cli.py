"""Typer commands for local ingestion workers, inspection, review, and publication."""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

import typer

from app.config import settings
from app.graph.in_memory import InMemoryGraphStore
from app.graph.neo4j_store import Neo4jGraphStore
from app.pipeline_v2.db import PipelineDatabase
from app.pipeline_v2.schemas import ReviewAction, ReviewDecisionRequest
from app.pipeline_v2.service import CurationPipeline

app = typer.Typer(no_args_is_help=True, help="Operate the durable v2 knowledge-graph pipeline.")


def _pipeline():
    """Build an application composition root for a CLI invocation."""

    graph_store = InMemoryGraphStore() if settings.graph_backend == "in_memory" else Neo4jGraphStore(settings)
    database = PipelineDatabase(settings.pipeline_database_url)
    database.initialise()
    return CurationPipeline(settings, database, graph_store)


@app.command()
def ingest(
    path: Path,
    graph: str = "default",
    process: bool = True,
    use_llm: bool | None = None,
) -> None:
    """Create a run for a local PDF/text source and optionally process it."""

    pipeline = _pipeline()
    run = pipeline.create_run(path, graph, use_llm)
    if process:
        run = pipeline.process_run(run.id)
    typer.echo(run.model_dump_json(indent=2))


@app.command("run")
def inspect_run(run_id: str) -> None:
    """Print one run's current state and accounting totals."""

    typer.echo(_pipeline().repository.get_run(run_id).model_dump_json(indent=2))


@app.command()
def retry(run_id: str) -> None:
    """Resume a failed run from its first incomplete stage."""

    typer.echo(_pipeline().process_run(run_id).model_dump_json(indent=2))


@app.command()
def worker(once: bool = False, poll_seconds: float = 2.0) -> None:
    """Lease and process queued local runs."""

    pipeline = _pipeline()
    worker_id = f"{socket.gethostname()}-{uuid_process_id()}"
    while True:
        run_id = pipeline.repository.acquire_next_run(worker_id)
        if run_id:
            try:
                pipeline.process_run(run_id)
            except Exception as exc:
                typer.echo(f"Run {run_id} failed: {exc}", err=True)
        if once:
            return
        time.sleep(poll_seconds)


@app.command("review-list")
def review_list(run_id: str | None = None, status: str = "OPEN", limit: int = 100) -> None:
    """Print quarantined candidates as JSON."""

    rows = _pipeline().repository.list_reviews(run_id, status, limit)
    typer.echo(json.dumps([row.model_dump(mode="json") for row in rows], indent=2))


@app.command("review-decide")
def review_decide(
    review_item_id: str,
    action: ReviewAction,
    reason: str,
    actor: str = "local-cli",
    target_entity_id: str | None = None,
    relation_type_id: str | None = None,
    canonical_name: str | None = None,
    entity_type: str | None = None,
) -> None:
    """Approve, reject, link, create, or map one review item."""

    pipeline = _pipeline()
    result = pipeline.review(
        ReviewDecisionRequest(
            review_item_id=review_item_id,
            action=action,
            actor=actor,
            reason=reason,
            target_entity_id=target_entity_id,
            relation_type_id=relation_type_id,
            canonical_name=canonical_name,
            entity_type=entity_type,
        )
    )
    typer.echo(result.model_dump_json(indent=2))


@app.command()
def publish(run_id: str) -> None:
    """Publish newly accepted records or retry a pending outbox event."""

    _pipeline().publish_run(run_id)
    typer.echo(f"Published accepted records for {run_id}")


def uuid_process_id() -> str:
    """Return a compact worker suffix without requiring platform-specific APIs."""

    from uuid import uuid4

    return uuid4().hex[:8]


if __name__ == "__main__":
    app()
