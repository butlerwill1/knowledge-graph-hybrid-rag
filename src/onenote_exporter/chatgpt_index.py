"""Build a local, source-linked search index for ChatGPT conversations.

The index deliberately separates faithful source records from derived retrieval
data.  Raw conversations remain authoritative; SQLite rows, FTS documents and
topic scores can always be rebuilt from them.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from onenote_exporter.chatgpt_reader import ChatGPTExportReader
from onenote_exporter.chatgpt_renderer import ChatGPTMarkdownRenderer, normalized_epoch_seconds


SCHEMA_VERSION = "1"
DATABASE_TOPIC = "databricks"
DATABRICKS_RELATED_TERMS = (
    "apache spark",
    "autoloader",
    "auto loader",
    "cloudfiles",
    "dbfs",
    "dbutils",
    "delta lake",
    "delta live tables",
    "lakehouse",
    "medallion architecture",
    "mlflow",
    "photon",
    "pyspark",
    "spark sql",
    "unity catalog",
)


@dataclass(frozen=True, slots=True)
class IndexedMessage:
    """Normalized representation of one node in a conversation graph."""

    node_id: str
    parent_node_id: str | None
    message_id: str
    role: str
    author_name: str | None
    create_time: str | None
    content_type: str
    text: str
    has_image: bool
    selected_path: bool
    path_sequence: int | None
    metadata_json: str


@dataclass(frozen=True, slots=True)
class TopicAssessment:
    """Explainable topic score assigned to a conversation."""

    topic: str
    score: int
    label: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IndexSummary:
    """Counts returned after a successful index build."""

    conversations: int
    messages: int
    turns: int
    databricks_candidates: int
    opening_image_databricks_candidates: int
    database_path: Path
    report_path: Path


def build_index(
    source_dir: Path,
    database_path: Path,
    *,
    silver_dir: Path | None = None,
    report_path: Path | None = None,
    overwrite: bool = False,
) -> IndexSummary:
    """Rebuild a deterministic SQLite/FTS5 index from a ChatGPT export."""

    database_path = database_path.resolve()
    report_path = (report_path or database_path.with_name("databricks-candidates.csv")).resolve()
    if database_path.exists() and not overwrite:
        raise FileExistsError(f"Index already exists: {database_path}. Use --overwrite to replace it.")

    database_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = database_path.with_suffix(database_path.suffix + ".building")
    if temporary_path.exists():
        temporary_path.unlink()

    markdown_paths = load_markdown_paths(silver_dir)
    reader = ChatGPTExportReader(source_dir)
    conversation_count = message_count = turn_count = 0
    candidate_count = image_candidate_count = 0
    report_rows: list[dict[str, Any]] = []

    try:
        connection = sqlite3.connect(temporary_path)
        try:
            create_schema(connection)
            connection.execute("BEGIN")
            for record in reader.iter_conversations():
                data = record.data
                conversation_id = record.conversation_id
                title = str(data.get("title") or "Untitled conversation")
                messages = normalize_messages(data)
                assessment = assess_databricks(title, messages)
                first_user = next(
                    (message for message in messages if message.selected_path and message.role == "user"),
                    None,
                )
                selected_count = sum(message.selected_path for message in messages)
                alternative_count = len(messages) - selected_count
                markdown_path = markdown_paths.get(conversation_id)

                connection.execute(
                    """
                    INSERT INTO conversations (
                        conversation_id, title, create_time, update_time, source_shard,
                        markdown_path, selected_message_count, alternative_message_count,
                        first_user_has_image, databricks_score, databricks_label,
                        databricks_reasons
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        title,
                        iso_timestamp(data.get("create_time")),
                        iso_timestamp(data.get("update_time")),
                        record.shard_name,
                        markdown_path,
                        selected_count,
                        alternative_count,
                        int(bool(first_user and first_user.has_image)),
                        assessment.score,
                        assessment.label,
                        json.dumps(assessment.reasons, ensure_ascii=False),
                    ),
                )
                insert_messages(connection, conversation_id, title, messages)
                turns = build_turns(messages)
                insert_turns(connection, conversation_id, title, turns)

                conversation_count += 1
                message_count += len(messages)
                turn_count += len(turns)
                if assessment.score:
                    candidate_count += 1
                    if "opening_user_image_with_databricks_context" in assessment.reasons:
                        image_candidate_count += 1
                    report_rows.append(
                        {
                            "score": assessment.score,
                            "label": assessment.label,
                            "conversation_id": conversation_id,
                            "create_time": iso_timestamp(data.get("create_time")) or "",
                            "title": title,
                            "first_user_has_image": int(bool(first_user and first_user.has_image)),
                            "reasons": ";".join(assessment.reasons),
                            "markdown_path": markdown_path or "",
                        }
                    )

            connection.execute(
                "INSERT INTO index_metadata (key, value) VALUES (?, ?)",
                ("schema_version", SCHEMA_VERSION),
            )
            connection.execute(
                "INSERT INTO index_metadata (key, value) VALUES (?, ?)",
                ("built_at", datetime.now(UTC).isoformat().replace("+00:00", "Z")),
            )
            connection.commit()
            connection.execute("PRAGMA optimize")
            connection.commit()
        finally:
            # sqlite3.Connection's context manager commits but does not close.
            # Closing explicitly is required before an atomic rename on Windows.
            connection.close()
        temporary_path.replace(database_path)
        write_topic_report(report_path, report_rows)
    except Exception:
        if temporary_path.exists():
            temporary_path.unlink()
        raise

    return IndexSummary(
        conversations=conversation_count,
        messages=message_count,
        turns=turn_count,
        databricks_candidates=candidate_count,
        opening_image_databricks_candidates=image_candidate_count,
        database_path=database_path,
        report_path=report_path,
    )


def create_schema(connection: sqlite3.Connection) -> None:
    """Create normalized tables and independent FTS5 retrieval tables."""

    connection.executescript(
        """
        PRAGMA foreign_keys = ON;
        PRAGMA journal_mode = DELETE;

        CREATE TABLE index_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE conversations (
            conversation_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            create_time TEXT,
            update_time TEXT,
            source_shard TEXT NOT NULL,
            markdown_path TEXT,
            selected_message_count INTEGER NOT NULL,
            alternative_message_count INTEGER NOT NULL,
            first_user_has_image INTEGER NOT NULL CHECK (first_user_has_image IN (0, 1)),
            databricks_score INTEGER NOT NULL,
            databricks_label TEXT NOT NULL,
            databricks_reasons TEXT NOT NULL
        );

        CREATE TABLE messages (
            rowid INTEGER PRIMARY KEY,
            conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
            node_id TEXT NOT NULL,
            parent_node_id TEXT,
            message_id TEXT NOT NULL,
            role TEXT NOT NULL,
            author_name TEXT,
            create_time TEXT,
            content_type TEXT NOT NULL,
            text TEXT NOT NULL,
            has_image INTEGER NOT NULL CHECK (has_image IN (0, 1)),
            selected_path INTEGER NOT NULL CHECK (selected_path IN (0, 1)),
            path_sequence INTEGER,
            metadata_json TEXT NOT NULL,
            UNIQUE (conversation_id, node_id)
        );

        CREATE INDEX messages_conversation_idx ON messages(conversation_id);
        CREATE INDEX messages_role_idx ON messages(role, selected_path);

        CREATE TABLE turns (
            rowid INTEGER PRIMARY KEY,
            conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
            turn_number INTEGER NOT NULL,
            user_node_id TEXT NOT NULL,
            assistant_node_ids TEXT NOT NULL,
            user_text TEXT NOT NULL,
            assistant_text TEXT NOT NULL,
            user_has_image INTEGER NOT NULL CHECK (user_has_image IN (0, 1)),
            UNIQUE (conversation_id, turn_number)
        );

        CREATE VIRTUAL TABLE message_fts USING fts5(
            title,
            text,
            role UNINDEXED,
            conversation_id UNINDEXED,
            node_id UNINDEXED,
            selected_path UNINDEXED,
            tokenize = 'unicode61 remove_diacritics 2'
        );

        CREATE VIRTUAL TABLE turn_fts USING fts5(
            title,
            user_text,
            assistant_text,
            conversation_id UNINDEXED,
            turn_number UNINDEXED,
            tokenize = 'unicode61 remove_diacritics 2'
        );
        """
    )


def normalize_messages(conversation: Mapping[str, Any]) -> list[IndexedMessage]:
    """Flatten graph nodes while retaining selected-path and branch provenance."""

    raw_mapping = conversation.get("mapping")
    if not isinstance(raw_mapping, Mapping):
        return []
    mapping = {str(key): value for key, value in raw_mapping.items()}
    selected_ids = ChatGPTMarkdownRenderer.primary_path(mapping, conversation.get("current_node"))
    sequence_by_id = {node_id: index for index, node_id in enumerate(selected_ids)}
    normalized: list[IndexedMessage] = []

    for node_id in ChatGPTMarkdownRenderer.sorted_node_ids(mapping):
        node = mapping[node_id]
        if not isinstance(node, Mapping):
            continue
        message = node.get("message")
        if not isinstance(message, Mapping):
            continue
        author = message.get("author") if isinstance(message.get("author"), Mapping) else {}
        content = message.get("content") if isinstance(message.get("content"), Mapping) else {}
        metadata = message.get("metadata") if isinstance(message.get("metadata"), Mapping) else {}
        normalized.append(
            IndexedMessage(
                node_id=node_id,
                parent_node_id=str(node.get("parent")) if node.get("parent") else None,
                message_id=str(message.get("id") or node_id),
                role=str(author.get("role") or "unknown"),
                author_name=str(author.get("name")) if author.get("name") else None,
                create_time=iso_timestamp(message.get("create_time")),
                content_type=str(content.get("content_type") or "unknown"),
                text=extract_content_text(content),
                has_image=content_has_image(content),
                selected_path=node_id in sequence_by_id,
                path_sequence=sequence_by_id.get(node_id),
                metadata_json=json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            )
        )
    return normalized


def extract_content_text(content: Mapping[str, Any]) -> str:
    """Extract human-readable text without indexing asset pointers or raw metadata."""

    content_type = str(content.get("content_type") or "")
    if content_type == "thoughts":
        return ""
    pieces: list[str] = []
    parts = content.get("parts")
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, str):
                pieces.append(part)
            elif isinstance(part, Mapping) and isinstance(part.get("text"), str):
                pieces.append(str(part["text"]))
    for key in ("text", "content"):
        value = content.get(key)
        if isinstance(value, str) and value not in pieces:
            pieces.append(value)
    return "\n\n".join(piece.strip() for piece in pieces if piece.strip())


def content_has_image(content: Mapping[str, Any]) -> bool:
    """Return whether a message contains an exported image part."""

    parts = content.get("parts")
    if not isinstance(parts, list):
        return False
    for part in parts:
        if not isinstance(part, Mapping):
            continue
        part_type = str(part.get("content_type") or "").casefold()
        if "image" in part_type:
            return True
        if any(key in part for key in ("image_url", "image_asset_pointer")):
            return True
    return False


def assess_databricks(title: str, messages: Iterable[IndexedMessage]) -> TopicAssessment:
    """Score Databricks evidence, including the opening exam-screenshot pattern."""

    message_list = list(messages)
    title_text = title.casefold()
    selected_user_text = "\n".join(
        message.text for message in message_list if message.selected_path and message.role == "user"
    ).casefold()
    selected_assistant_text = "\n".join(
        message.text
        for message in message_list
        if message.selected_path and message.role == "assistant"
    ).casefold()
    alternative_text = "\n".join(
        message.text for message in message_list if not message.selected_path
    ).casefold()
    all_text = "\n".join((title_text, selected_user_text, selected_assistant_text, alternative_text))
    first_user = next(
        (message for message in message_list if message.selected_path and message.role == "user"),
        None,
    )

    score = 0
    reasons: list[str] = []
    if "databricks" in title_text:
        score += 6
        reasons.append("databricks_in_title")
    if "databricks" in selected_user_text:
        score += 5
        reasons.append("databricks_in_selected_user_message")
    if "databricks" in selected_assistant_text:
        score += 2
        reasons.append("databricks_in_selected_assistant_message")
    if "databricks" in alternative_text and "databricks" not in (
        title_text + selected_user_text + selected_assistant_text
    ):
        score += 1
        reasons.append("databricks_only_in_alternative_branch")
    if first_user and first_user.has_image and "databricks" in all_text:
        score += 6
        reasons.append("opening_user_image_with_databricks_context")

    related_matches = sorted(term for term in DATABRICKS_RELATED_TERMS if term in all_text)
    if related_matches and score == 0:
        score = 1
        reasons.append("related_terms:" + ",".join(related_matches))

    if score >= 6:
        label = "high_confidence"
    elif score >= 2:
        label = "candidate"
    elif score == 1:
        label = "broad_candidate"
    else:
        label = "not_matched"
    return TopicAssessment(DATABASE_TOPIC, score, label, tuple(reasons))


def build_turns(messages: Iterable[IndexedMessage]) -> list[dict[str, Any]]:
    """Pair each selected user prompt with following assistant responses."""

    selected = sorted(
        (message for message in messages if message.selected_path),
        key=lambda message: message.path_sequence if message.path_sequence is not None else -1,
    )
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for message in selected:
        if message.role == "user":
            if current is not None:
                turns.append(current)
            current = {
                "user_node_id": message.node_id,
                "user_text": message.text,
                "user_has_image": message.has_image,
                "assistant_node_ids": [],
                "assistant_texts": [],
            }
        elif message.role == "assistant" and current is not None:
            current["assistant_node_ids"].append(message.node_id)
            if message.text:
                current["assistant_texts"].append(message.text)
    if current is not None:
        turns.append(current)
    return turns


def insert_messages(
    connection: sqlite3.Connection,
    conversation_id: str,
    title: str,
    messages: Iterable[IndexedMessage],
) -> None:
    """Insert normalized messages and searchable user/assistant text."""

    for message in messages:
        cursor = connection.execute(
            """
            INSERT INTO messages (
                conversation_id, node_id, parent_node_id, message_id, role,
                author_name, create_time, content_type, text, has_image,
                selected_path, path_sequence, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                message.node_id,
                message.parent_node_id,
                message.message_id,
                message.role,
                message.author_name,
                message.create_time,
                message.content_type,
                message.text,
                int(message.has_image),
                int(message.selected_path),
                message.path_sequence,
                message.metadata_json,
            ),
        )
        if message.text and message.role in {"user", "assistant"}:
            connection.execute(
                "INSERT INTO message_fts(rowid, title, text, role, conversation_id, node_id, selected_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    cursor.lastrowid,
                    title,
                    message.text,
                    message.role,
                    conversation_id,
                    message.node_id,
                    int(message.selected_path),
                ),
            )


def insert_turns(
    connection: sqlite3.Connection,
    conversation_id: str,
    title: str,
    turns: Iterable[dict[str, Any]],
) -> None:
    """Insert prompt/answer retrieval units and their FTS documents."""

    for turn_number, turn in enumerate(turns, start=1):
        assistant_text = "\n\n".join(turn["assistant_texts"])
        cursor = connection.execute(
            """
            INSERT INTO turns (
                conversation_id, turn_number, user_node_id, assistant_node_ids,
                user_text, assistant_text, user_has_image
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                turn_number,
                turn["user_node_id"],
                json.dumps(turn["assistant_node_ids"]),
                turn["user_text"],
                assistant_text,
                int(turn["user_has_image"]),
            ),
        )
        connection.execute(
            "INSERT INTO turn_fts(rowid, title, user_text, assistant_text, conversation_id, turn_number) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                cursor.lastrowid,
                title,
                turn["user_text"],
                assistant_text,
                conversation_id,
                turn_number,
            ),
        )


def search_turns(database_path: Path, query: str, limit: int = 20) -> list[dict[str, Any]]:
    """Return ranked prompt/answer matches with conversation provenance."""

    sql = """
        SELECT
            turn_fts.conversation_id,
            conversations.title,
            conversations.create_time,
            conversations.markdown_path,
            turn_fts.turn_number,
            turns.user_has_image,
            snippet(turn_fts, 1, '[', ']', ' … ', 24) AS user_snippet,
            snippet(turn_fts, 2, '[', ']', ' … ', 24) AS assistant_snippet,
            bm25(turn_fts, 6.0, 4.0, 1.0) AS rank
        FROM turn_fts
        JOIN turns ON turns.rowid = turn_fts.rowid
        JOIN conversations ON conversations.conversation_id = turn_fts.conversation_id
        WHERE turn_fts MATCH ?
        ORDER BY rank
        LIMIT ?
    """
    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, (query, limit))]


def load_markdown_paths(silver_dir: Path | None) -> dict[str, str]:
    """Load source-note paths from the optional silver conversation catalogue."""

    if silver_dir is None:
        return {}
    catalog_path = silver_dir.resolve() / "conversation-catalog.json"
    if not catalog_path.is_file():
        raise FileNotFoundError(f"Silver conversation catalogue not found: {catalog_path}")
    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"Silver conversation catalogue must contain a JSON array: {catalog_path}")
    return {
        str(item["conversation_id"]): str(item["path"])
        for item in payload
        if isinstance(item, Mapping) and item.get("conversation_id") and item.get("path")
    }


def write_topic_report(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    """Write a stable, reviewable Databricks candidate report."""

    fieldnames = [
        "score",
        "label",
        "conversation_id",
        "create_time",
        "title",
        "first_user_has_image",
        "reasons",
        "markdown_path",
    ]
    ordered = sorted(rows, key=lambda row: (-int(row["score"]), str(row["create_time"]), str(row["title"])))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(ordered)


def iso_timestamp(value: Any) -> str | None:
    """Normalize an export epoch, including millisecond values, to UTC ISO 8601."""

    seconds = normalized_epoch_seconds(value)
    if seconds is None:
        return None
    try:
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None
