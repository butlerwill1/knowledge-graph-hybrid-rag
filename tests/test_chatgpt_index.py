from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

import pytest

from onenote_exporter.chatgpt_index import (
    IndexedMessage,
    assess_databricks,
    build_index,
    content_has_image,
    normalize_messages,
    search_turns,
)


def text_message(message_id: str, role: str, text: str, timestamp: float) -> dict[str, object]:
    """Create the subset of an exported message required by index tests."""

    return {
        "id": message_id,
        "author": {"role": role, "name": None},
        "content": {"content_type": "text", "parts": [text]},
        "create_time": timestamp,
        "metadata": {},
    }


def image_message(message_id: str, timestamp: float) -> dict[str, object]:
    """Create an image-only opening user message like an exported screenshot."""

    return {
        "id": message_id,
        "author": {"role": "user", "name": None},
        "content": {
            "content_type": "multimodal_text",
            "parts": [
                {
                    "content_type": "image_asset_pointer",
                    "asset_pointer": "file-service://file-exam",
                    "width": 1000,
                    "height": 700,
                }
            ],
        },
        "create_time": timestamp,
        "metadata": {},
    }


def sample_conversation() -> dict[str, object]:
    """Return a selected screenshot turn plus an abandoned response branch."""

    return {
        "conversation_id": "conversation-1",
        "id": "conversation-1",
        "title": "Exam practice",
        "create_time": 1_700_000_000,
        "update_time": 1_700_000_003,
        "current_node": "answer",
        "mapping": {
            "root": {"id": "root", "parent": None, "message": None},
            "question": {
                "id": "question",
                "parent": "root",
                "message": image_message("question-message", 1_700_000_001),
            },
            "old-answer": {
                "id": "old-answer",
                "parent": "question",
                "message": text_message(
                    "old-message", "assistant", "An unrelated abandoned answer", 1_700_000_002
                ),
            },
            "answer": {
                "id": "answer",
                "parent": "question",
                "message": text_message(
                    "answer-message",
                    "assistant",
                    "For this Databricks question, choose Unity Catalog.",
                    1_700_000_003,
                ),
            },
        },
    }


def write_export(root: Path, conversations: list[dict[str, object]]) -> None:
    """Write a minimal valid ChatGPT conversation shard."""

    root.mkdir()
    (root / "conversations-000.json").write_text(
        json.dumps(conversations), encoding="utf-8"
    )


def test_content_has_image_recognizes_exported_asset_pointer() -> None:
    content = image_message("message", 1)["content"]

    assert isinstance(content, dict)
    assert content_has_image(content)


def test_normalize_messages_preserves_selected_path_and_alternative() -> None:
    messages = normalize_messages(sample_conversation())
    by_node = {message.node_id: message for message in messages}

    assert by_node["question"].selected_path
    assert by_node["question"].has_image
    assert by_node["answer"].selected_path
    assert not by_node["old-answer"].selected_path
    assert by_node["answer"].path_sequence == 2


def test_databricks_rule_scores_opening_image_with_later_context() -> None:
    assessment = assess_databricks("Exam practice", normalize_messages(sample_conversation()))

    assert assessment.label == "high_confidence"
    assert "opening_user_image_with_databricks_context" in assessment.reasons
    assert "databricks_in_selected_assistant_message" in assessment.reasons


def test_assistant_only_mention_without_image_remains_candidate() -> None:
    messages = [
        IndexedMessage(
            node_id="answer",
            parent_node_id="question",
            message_id="message",
            role="assistant",
            author_name=None,
            create_time=None,
            content_type="text",
            text="Databricks might be one option.",
            has_image=False,
            selected_path=True,
            path_sequence=1,
            metadata_json="{}",
        )
    ]

    assessment = assess_databricks("Cloud platforms", messages)

    assert assessment.label == "candidate"
    assert assessment.score == 2


def test_build_index_creates_searchable_turns_and_candidate_report(tmp_path: Path) -> None:
    source = tmp_path / "raw"
    silver = tmp_path / "silver"
    database = tmp_path / "index" / "chatgpt.sqlite"
    report = tmp_path / "index" / "databricks.csv"
    write_export(source, [sample_conversation()])
    silver.mkdir()
    (silver / "conversation-catalog.json").write_text(
        json.dumps(
            [
                {
                    "conversation_id": "conversation-1",
                    "path": "conversations/2023/11/exam.md",
                }
            ]
        ),
        encoding="utf-8",
    )

    summary = build_index(
        source,
        database,
        silver_dir=silver,
        report_path=report,
    )

    assert summary.conversations == 1
    assert summary.messages == 3
    assert summary.turns == 1
    assert summary.databricks_candidates == 1
    assert summary.opening_image_databricks_candidates == 1
    results = search_turns(database, '"unity catalog"')
    assert results[0]["conversation_id"] == "conversation-1"
    assert results[0]["user_has_image"] == 1
    assert results[0]["markdown_path"] == "conversations/2023/11/exam.md"

    with report.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["label"] == "high_confidence"
    assert "opening_user_image_with_databricks_context" in rows[0]["reasons"]

    with sqlite3.connect(database) as connection:
        selected = connection.execute(
            "SELECT selected_path FROM messages WHERE node_id = 'old-answer'"
        ).fetchone()
    assert selected == (0,)


def test_build_index_refuses_to_replace_database_without_overwrite(tmp_path: Path) -> None:
    source = tmp_path / "raw"
    database = tmp_path / "chatgpt.sqlite"
    write_export(source, [sample_conversation()])
    build_index(source, database)

    with pytest.raises(FileExistsError, match="Use --overwrite"):
        build_index(source, database)
