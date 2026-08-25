"""Optional targeted OpenRouter verifier for semantically ambiguous candidates."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.config import Settings
from app.pipeline_v2.schemas import VerificationStatus


class VerificationResponse(BaseModel):
    """Strict response expected from the second-pass semantic verifier."""

    model_config = ConfigDict(extra="forbid")
    status: VerificationStatus
    reason: str


@dataclass(frozen=True)
class VerificationResult:
    """Combine a semantic decision with provider accounting metadata."""

    status: VerificationStatus
    reason: str
    usage: dict[str, Any] = field(default_factory=dict)


class OpenRouterSemanticVerifier:
    """Ask a separate model only about one evidence-bound candidate at a time."""

    def __init__(self, settings: Settings) -> None:
        """Configure an OpenAI-compatible client with bounded retries and timeout."""

        from openai import OpenAI

        headers = {}
        if settings.openrouter_http_referer:
            headers["HTTP-Referer"] = settings.openrouter_http_referer
        if settings.openrouter_title:
            headers["X-OpenRouter-Title"] = settings.openrouter_title
        self.client = OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            default_headers=headers or None,
            timeout=settings.llm_request_timeout_seconds,
            max_retries=0,
        )
        self.model = settings.llm_verifier_model or settings.llm_model
        self.max_attempts = settings.llm_max_attempts

    def verify(self, kind: str, statement: str, evidence: str) -> VerificationResult:
        """Return SUPPORTED, UNSUPPORTED, or UNCERTAIN with per-call usage."""

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Verify whether the candidate is explicitly and unambiguously supported by the "
                                "provided source evidence. Do not use outside knowledge. Return UNCERTAIN when "
                                "wording, scope, endpoint roles, or reference resolution is ambiguous."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Candidate kind: {kind}\nCandidate: {statement}\nEvidence: {evidence}",
                        },
                    ],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "verification",
                            "strict": True,
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "status": {"type": "string", "enum": [item.value for item in VerificationStatus]},
                                    "reason": {"type": "string"},
                                },
                                "required": ["status", "reason"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    extra_body={"provider": {"require_parameters": True}},
                )
                parsed = VerificationResponse.model_validate_json(response.choices[0].message.content or "{}")
                usage = getattr(response, "usage", None)
                return VerificationResult(
                    parsed.status,
                    parsed.reason,
                    {
                        "response_id": getattr(response, "id", None),
                        "model": getattr(response, "model", self.model),
                        "input_tokens": getattr(usage, "prompt_tokens", None),
                        "output_tokens": getattr(usage, "completion_tokens", None),
                        "total_tokens": getattr(usage, "total_tokens", None),
                        "actual_cost_usd": getattr(usage, "cost", None),
                        "attempt": attempt,
                    },
                )
            except Exception as exc:
                last_error = exc
                if attempt < self.max_attempts:
                    time.sleep(min(2 ** (attempt - 1), 8))
        raise RuntimeError(f"Semantic verification failed after {self.max_attempts} attempts: {last_error}")
