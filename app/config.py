"""Load environment-backed settings and prepare local data directories."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or a local `.env` file."""

    app_name: str = Field(default="Knowledge Graph MVP", alias="APP_NAME")
    environment: str = Field(default="development", alias="ENVIRONMENT")
    raw_data_dir: Path = Field(default=Path("data/raw_pdfs"), alias="RAW_DATA_DIR")
    parsed_data_dir: Path = Field(default=Path("data/parsed"), alias="PARSED_DATA_DIR")
    extracted_data_dir: Path = Field(default=Path("data/extracted"), alias="EXTRACTED_DATA_DIR")
    vector_store_path: Path = Field(default=Path("data/vector_store.json"), alias="VECTOR_STORE_PATH")
    graph_backend: str = Field(default="in_memory", alias="GRAPH_BACKEND")
    neo4j_uri: str = Field(default="bolt://localhost:7687", alias="NEO4J_URI")
    neo4j_user: str = Field(default="neo4j", alias="NEO4J_USER")
    neo4j_password: str = Field(default="knowledgegraph", alias="NEO4J_PASSWORD")
    llm_api_key: str | None = Field(
        default=None,
        # Accept provider-specific names without coupling the extractor to one vendor.
        validation_alias=AliasChoices("LLM_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"),
    )
    llm_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "OPENROUTER_BASE_URL", "OPENAI_BASE_URL"),
    )
    llm_model: str = Field(
        default="openai/gpt-5",
        validation_alias=AliasChoices("LLM_MODEL", "OPENROUTER_MODEL", "OPENAI_MODEL"),
    )
    openrouter_http_referer: str | None = Field(default=None, alias="OPENROUTER_HTTP_REFERER")
    openrouter_title: str | None = Field(default=None, alias="OPENROUTER_TITLE")
    enable_llm_extraction: bool = Field(default=False, alias="ENABLE_LLM_EXTRACTION")
    llm_extraction_max_chunks: int = Field(default=25, alias="LLM_EXTRACTION_MAX_CHUNKS")
    llm_adjacent_context_chars: int = Field(default=2000, ge=0, alias="LLM_ADJACENT_CONTEXT_CHARS")
    llm_usage_log_path: Path = Field(default=Path("data/llm_usage.jsonl"), alias="LLM_USAGE_LOG_PATH")
    llm_input_cost_per_million: float | None = Field(default=None, alias="LLM_INPUT_COST_PER_MILLION")
    llm_output_cost_per_million: float | None = Field(default=None, alias="LLM_OUTPUT_COST_PER_MILLION")
    llm_cost_currency: str = Field(default="USD", alias="LLM_COST_CURRENCY")
    pipeline_database_url: str = Field(default="sqlite:///data/pipeline.db", alias="PIPELINE_DATABASE_URL")
    v2_default_graph: str = Field(default="default", alias="V2_DEFAULT_GRAPH")
    v2_taxonomy_profiles: str = Field(default="core,research,simulation", alias="V2_TAXONOMY_PROFILES")
    v2_scan_text_threshold: int = Field(default=50, ge=0, alias="V2_SCAN_TEXT_THRESHOLD")
    v2_auto_publish_confidence: float = Field(default=0.7, ge=0.0, le=1.0, alias="V2_AUTO_PUBLISH_CONFIDENCE")
    enable_llm_verification: bool = Field(default=False, alias="ENABLE_LLM_VERIFICATION")
    llm_verifier_model: str | None = Field(default=None, alias="LLM_VERIFIER_MODEL")
    llm_request_timeout_seconds: float = Field(default=180.0, gt=0, alias="LLM_REQUEST_TIMEOUT_SECONDS")
    llm_max_attempts: int = Field(default=3, ge=1, le=10, alias="LLM_MAX_ATTEMPTS")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    def ensure_directories(self) -> None:
        """Create parent directories required by local ingestion artefacts."""

        for path in (self.raw_data_dir, self.parsed_data_dir, self.extracted_data_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.vector_store_path.parent.mkdir(parents=True, exist_ok=True)
        self.llm_usage_log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.pipeline_database_url.startswith("sqlite:///"):
            Path(self.pipeline_database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

    @property
    def llm_extraction_ready(self) -> bool:
        """Return whether configuration is sufficient to make paid LLM calls."""

        return self.enable_llm_extraction and bool(self.llm_api_key)


# A single settings object is shared by the application composition layer.
settings = Settings()
settings.ensure_directories()
