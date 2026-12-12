# MAT Final Practice Hub

A Flask app for admission-test practice with question files, KaTeX Markdown,
flashcards, optional Gemini AI, local TTF fonts, and optional GitHub-backed data.

## Run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>. Marked, KaTeX, and built-in Google fonts load
from CDNs, so the browser needs internet access for those resources. The app
has no built-in authentication; protect it before public deployment. Use one
Gunicorn worker with GitHub-backed storage because cache and sync state are
process-local.

## Questions and files

Question files use this layout:

```markdown
### Q 1

Question stem; math uses KaTeX, e.g. $x^{2}$ or $\frac{1}{2}$.

* Option A

* Option B

* Option C

* Option D

## answer

C

## explanation

Explanation with $...$ inline or $$...$$ display math.

## status
```

Use **Files → Template** to view/copy the template, or **New question file**
to create a Markdown file. Existing files are not overwritten. Full blank
example: [`question_template.md`](question_template.md).

File names are `[Coaching]_[Mode]_[Phase]_[Subject]_[Number].md`, for example
`U_OFF_P_B_3.md` (UNMESH/MAP, Offline, Paper Final, Biology, file 3) or
`U_ON_MT_1.md` (UNMESH/MAP, Online, Model Test, file 1).

## Hand-calculation pad

A floating **Hand Calculation** button sits at the bottom-right of every
screen (above the mobile bottom nav; a round icon on very narrow phones). It
opens a small grid-paper pad for quick working:

- **Write** with a finger, stylus or mouse. Pick one of six ink colours or a
  custom colour, and choose a thin, medium or thick pen.
- **Move and zoom the paper.** Drag with two fingers to pan, pinch to zoom
  (50 %–400 %). The `−` / `+` buttons zoom in on the writing — around the
  middle of the ink, or where you last wrote — so nothing slides off the sheet;
  the reset button returns to 100 %, and `Ctrl`/`⌘` + scroll zooms around the
  pointer. On a desktop you can also hold **Space** and drag, or drag with the
  middle mouse button. Grid and ink move together, so written maths stays
  aligned, and pen width grows slightly with zoom so lines stay usable.
- **Eraser** rubs out ink under the cursor, **undo** steps back (including
  undoing a clear), **clear** empties the sheet, and **✕** or **Escape**
  closes the pad. On touch screens a tap outside it closes the pad too.
- The pad is mostly paper: a slim title bar, then the grid canvas filling about
  three quarters of the panel, with compact colour/pen/eraser controls beneath.
  A short usage hint appears on the paper once and fades away.
- Ink stays on the pad while it is closed and re-opened, survives rotation and
  resizing, and the pen colour/width choice is remembered per browser. In the
  dark theme the paper turns dark and the ink brightens so it stays readable.

All pad labels, tooltips and hints are in English. The pad is announced as a
dialog.

Storage changes sync to GitHub quietly in the background; there is no sync bar
on the home page.

## Flashcards, AI and fonts

- Flashcards are subject-wise Markdown files; KaTeX works in card content.
- AI can generate/edit question explanations and format cards. Formatting
  policies are sent through Gemini's `systemInstruction` field.
- Put `.ttf` files in `fonts/`, then refresh the app. They appear under
  **Settings → Font** and can be applied to the interface. The selected font
  is saved in browser settings.

Legacy image links like
`![sol](images/Final_Model_Test_Live_Exam_05/q100_sol1.png)` load from
`questions/images/` in local storage or `<DATA_PATH>/images/` on the configured
data branch. The app does not rename image files.

## Storage and configuration

By default, questions live in `questions/` and cards in `flashcard/`. GitHub
storage is enabled when `GITHUB_TOKEN` is set. By default the app reads/writes
this repository's `data` branch; set `DATA_REPO` to use another repository.
Existing edits sync in the background; question creation never overwrites a file.

| Variable | Default | Purpose |
|---|---|---|
| `QUESTIONS_DIR` | `questions/` | Local question directory |
| `FLASHCARD_DIR` | `flashcard/` | Local card directory |
| `GITHUB_TOKEN` | empty | GitHub storage token |
| `DATA_REPO` | `rafiulnoob-404/MAT_Final` | GitHub repository in `owner/repo` form |
| `DATA_BRANCH` | `data` | GitHub data branch |
| `DATA_PATH` | `questions` | Question directory in repository |
| `DATA_FC_PATH` | `flashcard` | Flashcard directory in repository |
| `SYNC_SECS` | `60` | Background sync interval |
| `GEMINI_API_KEY` | empty | Server-side Gemini API key |
| `GEMINI_MODEL` | `gemini-flash-lite-latest` | Gemini model |
| `MAX_UPLOAD_MB` | `32` | Maximum API request size |
| `PORT` | `5000` | Flask server port |

The app exposes question/index/status, flashcard, template, AI, health, sync,
font, and legacy image endpoints. PDF conversion and its optional dependencies
are not part of this app.
