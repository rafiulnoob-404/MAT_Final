# MAT Final Practice Hub

A Flask app for admission-test practice, Markdown flashcards, PDF imports and
optional Gemini explanations.

## Run locally

Python 3.10 or later is required.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>. The browser loads Marked, KaTeX and fonts from
CDNs; an internet connection is needed for those resources.

For deployment use `gunicorn app:app`. The app has no built-in authentication,
so protect it before exposing it publicly. Use one Gunicorn worker with
GitHub-backed storage because the cache and sync queue are process-local.

## Using the app

- **Questions:** filters are below the current question. The phase choices are
  Paper Final (P), Subject Final (S), Model Test (MT), and All. By default, All
  includes finals and model tests, with unattempted questions selected. A
  subject filter excludes model tests because they contain multiple subjects.
- **Files:** entries show the full coaching, mode, phase and subject names.
  Open a file to practise the whole file or an individual question. File
  practice includes attempted questions; shuffle and filters stay scoped to
  that file until **Clear file filter** or a dashboard subject is selected.
- **Cards:** flashcards are shown in one column. The editor's underline button
  and `<u>...</u>` / `<ins>...</ins>` formatting are supported in cards and
  question text.
- **AI:** configure Gemini on the server to generate or edit explanations and
  format cards. Usage counters are in memory and reset on restart.

## Storage

By default, question files are stored in `questions/` and subject-wise cards
in `flashcard/`. The filenames on disk or GitHub remain unchanged; only their
labels in the app are expanded. Question names use these patterns:

```text
U_OFF_P_B_3.md
R_ON_S_GK_2.md
U_ON_MT_1.md
```

GitHub storage is enabled only when both `GITHUB_TOKEN` and `DATA_REPO` are
set. Existing question/card edits are written locally with an atomic replace
or queued for background GitHub sync. PDF imports create a new file and never
overwrite an existing one.

## KaTeX Markdown questions

All questions, options and explanations use the `### Q N` / `## answer` /
`## explanation` / `## status` format with KaTeX math (`$...$` inline and
`$$...$$` display). In **Files**, use **Template** to view/copy the format or
**New question file** to write and save one without overwriting existing
progress. The full template, worked Bangla example and syntax guide are in
[`docs/QUESTION_TEMPLATE.md`](docs/QUESTION_TEMPLATE.md); the copyable blank
file is [`question_template.md`](question_template.md). PDF imports and math
glyph repair also convert extracted Unicode/plain math to KaTeX Markdown.

## PDF imports

In **Files → Add PDF**, select a Retina LMS result with `Question N`,
`Your answer:` and `Correct answer:`, or an Udvash result using a
SutonnyMJ/Bijoy font with `Question N` and `Solution:`. Udvash options may be
vertical or arranged in two or four columns. Retina's `Q1.` layout and other
layouts are not supported. Select the file details and optionally keep the
answer status; imported questions are renumbered from 1. When statuses are
kept, select **All questions** or practise from Files to revisit attempted
questions (the default status filter is Unattempted).

Raster figures imported from PDFs are embedded in Markdown and appear in explanations. Legacy Markdown links such as `![sol](images/Final_Model_Test_Live_Exam_05/q100_sol1.png)` are also supported. Store those assets under `questions/images/` locally, or under `<DATA_PATH>/images/` on `DATA_BRANCH` (the default data path is `questions/`). Keep the existing directory and filenames; the app serves them at `/images/...` without renaming.
Review figure placement, vector-only formulas, mixed Bengali/English words and
any conversion warnings against the PDF. Bijoy and Latin text can be ambiguous,
and embedded figures can make files large.

The standalone converter preserves source numbers and statuses by default:

```bash
python -m pdf2md.converter input.pdf -o output.md --assets assets
python -m pdf2md.converter input.pdf --renumber
python -m pdf2md.converter --help
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `QUESTIONS_DIR` | `questions/` | Local question directory |
| `FLASHCARD_DIR` | `flashcard/` | Local card directory |
| `GITHUB_TOKEN` | empty | GitHub storage token |
| `DATA_REPO` | empty | Repository in `owner/repo` form |
| `DATA_BRANCH` | `data` | GitHub data branch |
| `DATA_PATH` | `questions` | Question directory in the repository |
| `DATA_FC_PATH` | `flashcard` | Card directory in the repository |
| `SYNC_SECS` | `60` | Background sync interval |
| `GEMINI_API_KEY` | empty | Server-side Gemini API key |
| `GEMINI_MODEL` | `gemini-flash-lite-latest` | Gemini model |
| `PORT` | `5000` | Flask server port |

## Project layout and tests

```text
app.py          Flask entry point and storage wiring
tools/          Questions, cards, AI, configuration and routes
pdf2md/         PDF converter and upload route
static/         Browser JavaScript and styles
templates/      HTML interface
tests/          Automated tests
```

After installing the requirements, run:

```bash
python -m unittest discover -s tests -v
```

Main endpoints include `/api/index`, `/api/questions`, `/api/file/<name>`,
`/api/status`, `/api/cards`, `/api/pdf-convert`, `/api/ai/*`, `/api/sync`
and `/healthz`.
