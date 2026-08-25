# Relation Taxonomies

These YAML files define the controlled predicates accepted by the v2 graph. `core.yaml` contains broadly reusable relationships, `research.yaml` adds scholarly predicates, and `simulation.yaml` adds agent/scenario predicates.

Each relation declares a canonical ID, definition, aliases, allowed source and target entity types, direction, inverse when applicable, symmetry, and profile version. The LLM may propose free-form wording, but publication uses only an exact canonical ID or registered alias. Unknown predicates and invalid endpoint types go to the review queue.

Taxonomy files are validated by Pydantic at application start. Existing relation semantics should not be silently changed in place; add a new profile version and migrate reviewed mappings when a structural definition changes.
