# Markdown to Notion Uploader

A standalone pipeline for synchronising cleaned Markdown folders and their local
images into Notion. It is independent of the OneNote exporter and does not know
or care where the Markdown originated.

Suitable sources include:

- `cleaned-with-images` in this repository
- Any other local Markdown collection
- A Google Drive folder made available locally through Google Drive for desktop
- Output produced by a future Google Drive download job

## Behaviour

- Creates one Notion parent page for the selected source folder.
- Creates one child page per Markdown file.
- Converts headings, paragraphs, lists, quotations, dividers, code and basic
  inline formatting into native Notion blocks.
- Uploads referenced PNG, JPG, GIF and other supported files through Notion's
  File Upload API and inserts images at their Markdown positions.
- Stores Notion page IDs and content fingerprints in a local manifest.
- Skips unchanged notes and updates changed pages without creating duplicates.
- Writes manifest progress after every completed page, allowing interrupted runs
  to resume.
- Defaults to a dry run; Notion writes require `--apply`.
- Reports the number, combined size and largest size of images that will become
  native Notion image blocks before anything is uploaded.

## Do I need an API token?

Yes. Direct API uploads need a Notion internal connection or personal access
token. The token authenticates the uploader and determines which pages it can
access. Keep it in `.env`; never put it in a command, source file or Git remote.

In Notion:

1. Create an internal connection or personal access token.
2. Enable **Read content**, **Insert content** and **Update content**.
3. Add that connection to the parent page where imported sections should live.
4. Copy `.env.example` to `.env` and set `NOTION_API_TOKEN` and
   `NOTION_PARENT_PAGE_ID`.

The Notion plugin connection used by Codex does not expose its token to local
programs, so this standalone pipeline needs its own token.

## Install

From this directory:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Preview Psychology

```powershell
notion-upload `
  --source-dir "..\cleaned-with-images\Personal (Web)\Psychology" `
  --section-title Psychology `
  --state-path ".cache\psychology.notion-state.json"
```

The preview does not require a token and does not write to Notion. It should
report 37 pages on a first run.

## Apply

After reviewing the dry-run counts:

```powershell
notion-upload `
  --source-dir "..\cleaned-with-images\Personal (Web)\Psychology" `
  --section-title Psychology `
  --state-path ".cache\psychology.notion-state.json" `
  --apply
```

For a cautious live test, add `--max-pages 1`. Remove it after checking the first
page and its images in Notion.

## Google Drive

The simplest reliable option is Google Drive for desktop: select a folder that is
available offline and pass its local path to `--source-dir`. This keeps cloud
authentication separate from Notion authentication. A direct Google Drive API
adapter can be added later without changing the Notion synchronisation engine.

## Safety and limits

- `--apply` is required for any Notion write.
- API tokens are read only from the environment or `.env`.
- Image paths are resolved beneath the source directory; paths that escape it are
  rejected.
- Blocks are sent in batches of 100, matching Notion's API limit.
- Throttled and transient requests are retried.
- Files over 20 MB use multipart upload automatically.
- On a Free Notion workspace, individual files must remain within the plan's file
  size allowance.

## Tests

```powershell
pytest
```
