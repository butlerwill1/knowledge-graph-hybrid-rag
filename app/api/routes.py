"""Define HTTP endpoints for health checks, ingestion, and querying."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status

from app.models.schemas import IngestionResult, QueryRequest, QueryResponse
from app.pipeline_v2.schemas import ReviewDecisionRead, ReviewDecisionRequest, ReviewItemRead, RunRead

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Return a lightweight process health response."""

    return {"status": "ok"}


@router.post("/ingest/pdf", response_model=IngestionResult)
async def ingest_pdf(request: Request, response: Response, file: UploadFile = File(...)) -> IngestionResult:
    """Save an uploaded source file and run the synchronous ingestion pipeline."""

    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required.")
    # Persist the source before parsing so generated records retain a stable path.
    destination = Path(request.app.state.settings.raw_data_dir) / Path(file.filename).name
    destination.write_bytes(await file.read())
    response.headers["Deprecation"] = "true"
    response.headers["Sunset"] = "Wed, 31 Dec 2026 23:59:59 GMT"
    response.headers["Link"] = '</v2/ingestion-runs>; rel="successor-version"'
    return request.app.state.ingestion_pipeline.ingest_file(destination)


@router.post("/v2/ingestion-runs", response_model=RunRead, status_code=status.HTTP_201_CREATED)
async def create_ingestion_run(
    request: Request,
    file: UploadFile = File(...),
    graph_name: str | None = Form(default=None),
    process: bool = Form(default=True),
    use_llm: bool | None = Form(default=None),
) -> RunRead:
    """Save a PDF/text source, create a durable v2 run, and optionally process it now."""

    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required.")
    filename = Path(file.filename).name
    if Path(filename).suffix.casefold() not in {".pdf", ".txt"}:
        raise HTTPException(status_code=415, detail="Only PDF and UTF-8 text sources are supported.")
    destination = Path(request.app.state.settings.raw_data_dir) / filename
    destination.write_bytes(await file.read())
    try:
        run = request.app.state.curation_pipeline.create_run(destination, graph_name, use_llm)
        return request.app.state.curation_pipeline.process_run(run.id) if process else run
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/v2/ingestion-runs/{run_id}", response_model=RunRead)
def get_ingestion_run(request: Request, run_id: str) -> RunRead:
    """Return progress, candidate counts, review count, and actual LLM cost."""

    try:
        return request.app.state.curation_pipeline.repository.get_run(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/v2/ingestion-runs/{run_id}/retry", response_model=RunRead)
def retry_ingestion_run(request: Request, run_id: str) -> RunRead:
    """Resume a failed run from its first stage without a successful attempt."""

    try:
        return request.app.state.curation_pipeline.process_run(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/v2/review-items", response_model=list[ReviewItemRead])
def list_review_items(
    request: Request, run_id: str | None = None, item_status: str = "OPEN", limit: int = 100
) -> list[ReviewItemRead]:
    """List quarantined candidates awaiting review."""

    return request.app.state.curation_pipeline.repository.list_reviews(run_id, item_status, min(limit, 500))


@router.post("/v2/review-decisions", response_model=ReviewDecisionRead)
def create_review_decision(request: Request, command: ReviewDecisionRequest) -> ReviewDecisionRead:
    """Apply and audit one review action, then publish newly accepted records."""

    try:
        return request.app.state.curation_pipeline.review(command)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/query", response_model=QueryResponse)
def query(request: Request, payload: QueryRequest) -> QueryResponse:
    """Retrieve graph and vector evidence, then assemble a grounded response."""

    evidence, graph_facts = request.app.state.retrieval_engine.retrieve(payload)
    return request.app.state.answer_service.build_response(payload.question, evidence, graph_facts)
