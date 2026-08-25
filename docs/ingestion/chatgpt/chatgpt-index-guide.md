# Looking at the ChatGPT search index

The local index is a SQLite database at:

```text
knowledge/index/chatgpt.sqlite
```

It is generated from the private ChatGPT export and is ignored by Git. It contains
private conversation content, so do not upload it to a public repository or share it
without reviewing the contents first.

## The short version

Open `knowledge/index/chatgpt.sqlite` in **DB Browser for SQLite**. Start with the
`conversations`, `messages`, and `turns` tables. Use the **Execute SQL** tab for search.

Do not edit the database while exploring it. The application can rebuild it from the
source export, but read-only exploration avoids accidental changes.

## What the tables mean

| Table | One row represents | Why it is useful |
| --- | --- | --- |
| `conversations` | One ChatGPT conversation | Title, dates, source Markdown path, image flag and Databricks classification |
| `messages` | One message node | User/assistant role, selected versus alternative branch, text and provenance |
| `turns` | One selected user prompt plus its following assistant response(s) | Best table for reading a question in its answer context |
| `message_fts` | A searchable full-text version of messages | Use through SQL search; it is not intended for ordinary browsing |
| `turn_fts` | A searchable full-text version of turns | The normal search target for finding useful answer context |

The tables named `message_fts_idx`, `message_fts_data`, `message_fts_content` and
similar are internal FTS5 storage tables. They are not a readable list of words and
documents. In particular, `message_fts_idx.pgno` is an internal compressed index page,
not a conversation, Markdown page or result count.

## Browse the archive without SQL

1. Open DB Browser for SQLite.
2. Select **Open Database** and choose `knowledge/index/chatgpt.sqlite`.
3. Open **Browse Data**.
4. In the **Table** dropdown, select `conversations`, `messages`, or `turns`.
5. Use the column filters to narrow by title, role, date or `first_user_has_image`.

For an overview of the Databricks candidates, also open:

```text
knowledge/index/databricks-candidates.csv
```

It is a review report rather than a statement that every listed conversation definitely
belongs to one specific project.

## Search the conversations

Open **Execute SQL**, paste one query below, then click the blue run button.

### Find conversations mentioning Databricks

```sql
SELECT
    c.conversation_id,
    c.title,
    c.create_time,
    c.markdown_path,
    COUNT(*) AS matching_messages
FROM message_fts
JOIN conversations AS c
    ON c.conversation_id = message_fts.conversation_id
WHERE message_fts MATCH 'databricks'
GROUP BY
    c.conversation_id,
    c.title,
    c.create_time,
    c.markdown_path
ORDER BY matching_messages DESC, c.create_time DESC;
```

This returns one row per conversation. A match count above one means the word appeared
in more than one indexed message or title field; it is not a relevance score.

### Read matching question-and-answer excerpts

```sql
SELECT
    c.title,
    c.create_time,
    turn_fts.turn_number,
    snippet(turn_fts, 1, '[', ']', ' ... ', 30) AS user_prompt,
    snippet(turn_fts, 2, '[', ']', ' ... ', 40) AS assistant_response,
    c.markdown_path
FROM turn_fts
JOIN conversations AS c
    ON c.conversation_id = turn_fts.conversation_id
WHERE turn_fts MATCH 'databricks'
ORDER BY bm25(turn_fts)
LIMIT 100;
```

Words inside square brackets are the matching terms. `bm25` is FTS5's relevance ranking:
smaller (more negative) values rank first, so it is normal for those numbers to look odd.

### Search for a phrase

```sql
SELECT
    c.title,
    c.create_time,
    turn_fts.turn_number,
    snippet(turn_fts, 1, '[', ']', ' ... ', 30) AS user_prompt,
    snippet(turn_fts, 2, '[', ']', ' ... ', 40) AS assistant_response,
    c.markdown_path
FROM turn_fts
JOIN conversations AS c
    ON c.conversation_id = turn_fts.conversation_id
WHERE turn_fts MATCH '"unity catalog"'
ORDER BY bm25(turn_fts)
LIMIT 100;
```

Replace `"unity catalog"` with another exact phrase. Other examples:

```sql
WHERE turn_fts MATCH 'delta AND merge'
WHERE turn_fts MATCH 'pyspark OR spark'
WHERE turn_fts MATCH 'lake*'
```

### Find the screenshot-led Databricks candidates

```sql
SELECT
    title,
    create_time,
    databricks_score,
    databricks_label,
    databricks_reasons,
    markdown_path
FROM conversations
WHERE first_user_has_image = 1
  AND databricks_reasons LIKE
      '%opening_user_image_with_databricks_context%'
ORDER BY create_time DESC;
```

This rule means: the first selected user message includes an exported image and
`Databricks` appears in the human-readable conversation title or message text. It is
a strong way to find screenshot-led exam practice, but it remains an inferred topic
label rather than recovered ChatGPT Project membership.

## See a readable vocabulary summary

The internal `*_idx` tables are not intended for this. Instead, run these two statements
in the same **Execute SQL** session:

```sql
CREATE VIRTUAL TABLE temp.message_vocabulary
USING fts5vocab(main, 'message_fts', 'row');

SELECT
    term,
    doc AS matching_messages,
    cnt AS total_occurrences
FROM temp.message_vocabulary
WHERE term LIKE 'data%'
ORDER BY matching_messages DESC;
```

This gives a clean word-frequency view. `matching_messages` means messages containing a
term, not distinct conversations. To see distinct conversations, use the first
Databricks query above.

The temporary vocabulary table lasts only until you close the database connection. That
is deliberate: it is a safe inspection aid and does not alter the stored index.

## Open the source note

Every search result includes `markdown_path`, relative to `knowledge/ChatGPT`. For
example, a path such as:

```text
conversations/2025/05/2025-05-04 - Example--abc123.md
```

corresponds to:

```text
knowledge/ChatGPT/conversations/2025/05/2025-05-04 - Example--abc123.md
```

That Markdown note is the readable, faithful source record. The database is for finding
it quickly; the source note gives the full conversation, metadata, alternatives and raw
record when you need context.
