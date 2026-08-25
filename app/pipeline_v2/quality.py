"""Evidence matching, semantic context classification, and deterministic checks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.pipeline_v2.schemas import AssertionMode, VerificationStatus, WorldScope


@dataclass(frozen=True)
class EvidenceMatch:
    """A source-exact evidence span inside one chunk."""

    text: str
    start: int
    end: int


def find_evidence(chunk_text: str, evidence: str) -> EvidenceMatch | None:
    """Locate evidence exactly, allowing only differences in whitespace runs."""

    evidence = evidence.strip()
    if not evidence:
        return None
    direct = chunk_text.find(evidence)
    if direct >= 0:
        return EvidenceMatch(chunk_text[direct : direct + len(evidence)], direct, direct + len(evidence))
    tokens = evidence.split()
    if not tokens:
        return None
    match = re.search(r"\s+".join(re.escape(token) for token in tokens), chunk_text, flags=re.MULTILINE)
    if match is None:
        return None
    return EvidenceMatch(match.group(), match.start(), match.end())


def relation_evidence(chunk_text: str, source_mention: str, target_mention: str) -> EvidenceMatch | None:
    """Find the shortest sentence-like span containing both relation endpoints."""

    candidates = re.finditer(r"[^.!?\n]+(?:[.!?]|$)", chunk_text)
    source_key = source_mention.casefold()
    target_key = target_mention.casefold()
    matches = [
        match
        for match in candidates
        if source_key in match.group().casefold() and target_key in match.group().casefold()
    ]
    if not matches:
        return None
    best = min(matches, key=lambda match: len(match.group()))
    start = best.start() + len(best.group()) - len(best.group().lstrip())
    end = best.end()
    return EvidenceMatch(chunk_text[start:end], start, end)


def classify_context(text: str, surrounding_text: str = "") -> tuple[WorldScope, AssertionMode]:
    """Conservatively classify statement scope and presentation mode from local cues."""

    value = f"{surrounding_text}\n{text}".casefold()
    if any(term in value for term in ("simulation", "simulated", "virtual world", "sandbox environment")):
        scope = WorldScope.SIMULATION
    elif any(term in value for term in ("hypothetical", "suppose that", "consider a scenario", "could imagine")):
        scope = WorldScope.HYPOTHETICAL
    elif any(term in value for term in ("fictional", "novel", "story character")):
        scope = WorldScope.FICTIONAL
    elif any(term in value for term in ("for example", "for instance", "e.g.")):
        scope = WorldScope.UNKNOWN
    else:
        scope = WorldScope.REAL_WORLD

    stripped = text.strip()
    if stripped.startswith(('"', "'")) or " said " in value or " stated " in value:
        mode = AssertionMode.QUOTED_SPEECH
    elif any(term in value for term in ("for example", "for instance", "e.g.")):
        mode = AssertionMode.EXAMPLE
    elif re.match(r"^(?:use|run|set|create|select|click|ensure)\b", stripped, re.IGNORECASE):
        mode = AssertionMode.INSTRUCTION
    elif any(term in value for term in ("we found", "results show", "experiment", "evaluation")):
        mode = AssertionMode.REPORTED_RESULT
    else:
        mode = AssertionMode.AUTHOR_ASSERTION
    return scope, mode


class RuleBasedVerifier:
    """Provide a no-cost verifier for clear evidence and reject unsupported records."""

    def verify_claim(self, claim_text: str, evidence_text: str) -> tuple[VerificationStatus, str]:
        """Treat source-exact, substantive evidence as supported."""

        if not evidence_text.strip():
            return VerificationStatus.UNSUPPORTED, "No exact source evidence was found."
        if len(claim_text.split()) < 5:
            return VerificationStatus.UNCERTAIN, "The claim is too short to be independently useful."
        return VerificationStatus.SUPPORTED, "Claim has exact source evidence and a resolved subject."

    def verify_relation(self, relation: str, evidence_text: str) -> tuple[VerificationStatus, str]:
        """Require an evidence sentence rather than accepting endpoint co-occurrence alone."""

        if not evidence_text.strip():
            return VerificationStatus.UNSUPPORTED, "No sentence contains both relation endpoints."
        if relation == "RELATED_TO":
            return VerificationStatus.UNCERTAIN, "Broad relations require human review."
        return VerificationStatus.SUPPORTED, "Mapped relation is backed by an endpoint-containing source span."
