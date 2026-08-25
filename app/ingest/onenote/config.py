from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

from dotenv import load_dotenv


DEFAULT_SCOPES = ("Notes.Read", "User.Read")


def _env_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ExportConfig:
    client_id: str
    tenant_id: str = "consumers"
    output_dir: Path = Path("knowledge")
    token_cache_path: Path = Path(".cache/msal_token_cache.bin")
    graph_base_url: str = "https://graph.microsoft.com/v1.0"
    log_level: str = "INFO"
    timeout_seconds: int = 60
    max_retries: int = 5
    min_request_interval_seconds: float = 10.0
    overwrite: bool = False
    user_agent: str = "onenote-knowledge-exporter/0.1.0"
    scopes: tuple[str, ...] = DEFAULT_SCOPES

    @classmethod
    def from_env(cls) -> "ExportConfig":
        load_dotenv()

        client_id = os.getenv("ONENOTE_EXPORTER_CLIENT_ID", "").strip()
        if not client_id:
            raise ValueError(
                "Missing ONENOTE_EXPORTER_CLIENT_ID. Set it in the environment or .env file."
            )

        return cls(
            client_id=client_id,
            tenant_id=os.getenv("ONENOTE_EXPORTER_TENANT_ID", "consumers").strip(),
            output_dir=Path(os.getenv("ONENOTE_EXPORTER_OUTPUT_DIR", "knowledge")),
            token_cache_path=Path(
                os.getenv(
                    "ONENOTE_EXPORTER_TOKEN_CACHE_PATH",
                    ".cache/msal_token_cache.bin",
                )
            ),
            graph_base_url=os.getenv(
                "ONENOTE_EXPORTER_GRAPH_BASE_URL",
                "https://graph.microsoft.com/v1.0",
            ).rstrip("/"),
            log_level=os.getenv("ONENOTE_EXPORTER_LOG_LEVEL", "INFO").upper(),
            timeout_seconds=int(os.getenv("ONENOTE_EXPORTER_TIMEOUT_SECONDS", "60")),
            max_retries=int(os.getenv("ONENOTE_EXPORTER_MAX_RETRIES", "5")),
            min_request_interval_seconds=float(
                os.getenv("ONENOTE_EXPORTER_MIN_REQUEST_INTERVAL_SECONDS", "10")
            ),
            overwrite=_env_bool("ONENOTE_EXPORTER_OVERWRITE", False),
        )

    def with_overrides(
        self,
        *,
        output_dir: Path | None = None,
        log_level: str | None = None,
        overwrite: bool | None = None,
    ) -> "ExportConfig":
        return replace(
            self,
            output_dir=output_dir or self.output_dir,
            log_level=log_level or self.log_level,
            overwrite=self.overwrite if overwrite is None else overwrite,
        )
