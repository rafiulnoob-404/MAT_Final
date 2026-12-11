# Question template — KaTeX Markdown

Every question file in this app (PDF imports, hand-written files and AI
explanations) uses **one** layout: Markdown with **KaTeX** for all math.
Copy the blank template below, or use **Files → New question file** /
**Files → Template** in the app (the same text is served by
`GET /api/template`).

## Blank template

```markdown
### Q 1

প্রশ্নের স্টেম এখানে লিখুন। গাণিতিক অংশ KaTeX-এ লিখুন, যেমন $x^{2}$, $\frac{1}{2}$, $\pi$।

* প্রথম অপশন

* দ্বিতীয় অপশন

* তৃতীয় অপশন

* চতুর্থ অপশন

## answer

A

## explanation

ব্যাখ্যা এখানে লিখুন। প্রয়োজনে $...$ inline বা $$...$$ display KaTeX ব্যবহার করুন।

## status

```

## Worked example (stationary wave)

```markdown
### Q 1

স্থির তরঙ্গে মূল তরঙ্গ এবং প্রতিফলিত তরঙ্গের মধ্যে দশা বৈষম্য কত?

* $\dfrac{\pi}{4}$

* $\dfrac{\pi}{2}$

* $\pi$

* 2$\pi$

## answer

C

## explanation

Is-763; (9.7-স্থির তরঙ্গ); স্থির তরঙ্গে প্রতিফলিত তরঙ্গ ও মূল তরঙ্গের প্রকৃতি অভিন্ন থাকলেও তাদের মধ্যে দশা বৈষম্য 180° হয়। একটি সুস্পন্দ ও একটি নিস্পন্দ বিন্দুর অন্তর্বর্তী দূরত্ব $\frac{\lambda}{4}$; পরপর দুটি সুস্পন্দ বা নিস্পন্দ বিন্দুর অন্তর্বর্তী দূরত্ব $\frac{\lambda}{2}$ ।

## status

```

## Layout rules

| Part | Rule |
|---|---|
| `### Q N` | One block per question. `N` is the question number in the file. |
| Stem | Bangla/English text. All math in `$...$` (see KaTeX below). Blank lines inside the stem make new paragraphs. |
| Options | One `* ` (or `- `) line per option, in A–D order. A blank line between options is the template style (optional for the parser). A wrapped option continues on the next line without `*`. |
| `## answer` | One letter: `A`, `B`, `C` or `D` (also `1`–`4` / `ক`–`ঘ` / `১`–`৪` are accepted). |
| `## explanation` | Markdown + KaTeX. Supports `**bold**`, `*italic*`, `<u>…</u>`, `<mark>…</mark>`, `> blockquote`, lists, tables and `![alt](…)` figures. |
| `## status` | Empty (unattempted), or `correct`, `incorrect`, `skipped`. The app writes this when you answer; you normally leave it empty. |

File names (unchanged on disk/GitHub):

```text
U_OFF_P_B_3.md   UNMESH, Offline, Paper Final, Biology, file 3
R_ON_S_GK_2.md   RETINA, Online, Subject Final, General Knowledge, file 2
U_ON_MT_1.md     UNMESH, Online, Model Test, file 1 (no subject)
```

## KaTeX — how to write math

| You write | You get |
|---|---|
| `$x^{2}$` | $x^{2}$ (superscript) |
| `$H_{2}O$` | $H_{2}O$ (subscript) |
| `$\frac{1}{2}$` | $\frac{1}{2}$ (fraction) |
| `$\dfrac{\pi}{4}$` | $\dfrac{\pi}{4}$ (display-size fraction, inline) |
| `$\sqrt{x}$` | $\sqrt{x}$ (root) |
| `$\lambda$`, `$\pi$`, `$\alpha$` | $\lambda$, $\pi$, $\alpha$ (Greek) |
| `$\times$`, `$\div$`, `$\pm$`, `$\approx$`, `$\neq$`, `$\leq$`, `$\geq$`, `$\infty$`, `$\rightarrow$` | $\times$, $\div$, $\pm$, $\approx$, $\neq$, $\leq$, $\geq$, $\infty$, $\rightarrow$ |
| `$180^\circ$` | $180^\circ$ (degree) |
| `$$E = mc^{2}$$` | $$E = mc^{2}$$ (display math, own line) |
| `$2\pi$` | $2\pi$ (number + symbol, no space needed) |

Rules:

- **Always wrap math in `$...$`** (inline) or `$$...$$` (display). Never write
  flattened Unicode math (`H₂O`, `x²`, `1/2`, `√(x)`, `π`, `×`) and never write
  `a/b` for a fraction — use `$\frac{a}{b}$`.
- Fractions: `\frac{num}{den}`; use `\dfrac` when the fraction should be
  display-size inside an option (as in the worked example).
- Sub/superscripts: `_{...}` / `^{...}` with braces, e.g. `$x_{1}^{2}$`.
- Units and text inside math: keep units outside `$...$` when possible
  (`$5\ \text{m/s}$` also works). `%` outside math is fine (`10%`).
- A literal dollar sign is `\$`. A single unmatched `$` breaks rendering —
  always close the pair.

## What the app does automatically

- **PDF imports** (`Files → Add PDF`, `python -m pdf2md.converter`) emit
  this template with KaTeX math (`pdf2md.katex.texify`): stacked fractions
  become `\frac`, radicals `\sqrt`, sub/superscripts `_{}`/`^{}`, Greek and
  symbols `\pi`/`\times`/… — never `1/2` or `H₂O`.
- **Glyph repair** (`POST /api/repair-text`, `repair_stored_text`) rewrites
  old files the same way, so legacy Unicode math becomes KaTeX without
  touching Bangla text or embedded figures.
- **AI explanations and card formatting** are prompted to output KaTeX
  Markdown only (see `tools/ai.py`).
- **Cards** (`flashcard/`) are free-form Markdown + KaTeX with the same
  `$...$` / `$$...$$` syntax; the card editor preserves KaTeX across saves.
