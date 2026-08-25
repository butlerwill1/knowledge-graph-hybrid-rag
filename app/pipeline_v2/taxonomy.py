"""Load and enforce versioned controlled relation taxonomy profiles."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


def normalise_relation(value: str) -> str:
    """Convert free-form relation wording into a lookup key."""

    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", value.casefold())).strip("_")


class RelationDefinition(BaseModel):
    """Define a canonical predicate and the endpoint types it permits."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    description: str
    aliases: list[str] = Field(default_factory=list)
    source_types: list[str]
    target_types: list[str]
    direction: str = "directed"
    inverse: str | None = None
    symmetric: bool = False
    deprecated: bool = False

    def accepts(self, source_type: str, target_type: str) -> bool:
        """Return whether entity types satisfy this predicate's contract."""

        source_ok = "*" in self.source_types or source_type in self.source_types
        target_ok = "*" in self.target_types or target_type in self.target_types
        return source_ok and target_ok


class TaxonomyProfile(BaseModel):
    """Validate one independently versioned relation profile."""

    model_config = ConfigDict(extra="forbid")
    profile: str
    version: str
    relations: list[RelationDefinition]

    @model_validator(mode="after")
    def ensure_unique_ids(self) -> "TaxonomyProfile":
        """Reject duplicate IDs within a profile before mapping starts."""

        ids = [relation.id for relation in self.relations]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Duplicate relation ID in taxonomy profile {self.profile}")
        return self


class RelationTaxonomy:
    """Resolve extractor wording to canonical, type-checked relation definitions."""

    def __init__(self, profiles: list[TaxonomyProfile]) -> None:
        """Build canonical and alias indexes while rejecting cross-profile conflicts."""

        self.profiles = profiles
        self.by_id: dict[str, tuple[RelationDefinition, str]] = {}
        self.by_alias: dict[str, tuple[RelationDefinition, str]] = {}
        for profile in profiles:
            for relation in profile.relations:
                existing = self.by_id.get(relation.id)
                if existing and existing[0] != relation:
                    raise ValueError(f"Conflicting relation definition: {relation.id}")
                value = (relation, profile.version)
                self.by_id[relation.id] = value
                for alias in [relation.id, *relation.aliases]:
                    key = normalise_relation(alias)
                    prior = self.by_alias.get(key)
                    if prior and prior[0].id != relation.id:
                        raise ValueError(f"Ambiguous relation alias: {alias}")
                    self.by_alias[key] = value

    @classmethod
    def load(cls, profile_names: list[str], directory: Path | None = None) -> "RelationTaxonomy":
        """Load requested YAML profiles from the packaged taxonomy directory."""

        root = directory or Path(__file__).resolve().parents[1] / "taxonomies"
        profiles = [
            TaxonomyProfile.model_validate(yaml.safe_load((root / f"{name}.yaml").read_text()))
            for name in profile_names
        ]
        return cls(profiles)

    def map(self, raw_relation: str) -> tuple[RelationDefinition, str] | None:
        """Return the canonical definition and version for an exact alias match."""

        return self.by_alias.get(normalise_relation(raw_relation))
