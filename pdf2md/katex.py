"""Plain/Unicode math -> KaTeX Markdown (``$...$``).

The whole app stores questions and cards as Markdown.  Math inside that
Markdown is KaTeX: inline ``$...$`` (and ``$$...$$`` for display math
written by hand).  PDF conversion, glyph repair and AI output all funnel
through :func:`texify` so a stored file never contains flattened Unicode
math such as ``H₂O``, ``x²``, ``1/2`` or ``√(x)``.

``texify`` is deliberately conservative:

* text that is already KaTeX (``$...$``, ``$$...$$``, ``\\(...\\)``,
  ``\\[...\\]``), code spans, HTML tags, Markdown images/links and
  embedded ``data:`` figures are copied verbatim;
* Bangla and ordinary English words are never wrapped;
* only tokens that look like math (sub/superscripts, Greek letters,
  ``/``, ``√``, ``×``, ``=``, ``^``, ``_``, ...) are converted and
  wrapped in ``$...$``.

The function is idempotent: ``texify(texify(x)) == texify(x)``.
"""

from __future__ import annotations

import re

# --- Unicode sub/superscripts -> ASCII (for _{...} / ^{...}) ----------------
_SUB_MAP = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6",
    "₇": "7", "₈": "8", "₉": "9", "₊": "+", "₋": "-", "₌": "=", "₍": "(",
    "₎": ")", "ₙ": "n", "ₖ": "k", "ₘ": "m", "ₐ": "a", "ₑ": "e", "ₕ": "h",
    "ᵢ": "i", "ⱼ": "j", "ₗ": "l", "ₒ": "o", "ₚ": "p", "ᵣ": "r", "ₛ": "s",
    "ₜ": "t", "ᵤ": "u", "ᵥ": "v", "ₓ": "x", "ₔ": "e", "ₒ": "o",
}
_SUP_MAP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
    "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-", "⁼": "=", "⁽": "(",
    "⁾": ")", "ⁿ": "n", "ⁱ": "i", "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d",
    "ᵉ": "e", "ᶠ": "f", "ᵍ": "g", "ʰ": "h", "ⁱ": "i", "ʲ": "j", "ᵏ": "k",
    "ˡ": "l", "ᵐ": "m", "ⁿ": "n", "ᵒ": "o", "ᵖ": "p", "ʳ": "r", "ˢ": "s",
    "ᵗ": "t", "ᵘ": "u", "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z",
}
_SUB_CHARS = "".join(_SUB_MAP)
_SUP_CHARS = "".join(_SUP_MAP)

# --- Greek letters and math symbols -> LaTeX commands -----------------------
_GREEK = {
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "ϵ": r"\epsilon", "ζ": r"\zeta", "η": r"\eta",
    "θ": r"\theta", "ϑ": r"\theta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "µ": r"\mu", "ν": r"\nu", "ξ": r"\xi",
    "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma", "ς": r"\sigma",
    "τ": r"\tau", "υ": r"\upsilon", "φ": r"\phi", "ϕ": r"\phi",
    "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi",
    "Ψ": r"\Psi", "Ω": r"\Omega",
}
_SYMBOLS = {
    "×": r"\times", "÷": r"\div", "±": r"\pm", "∓": r"\mp",
    "≈": r"\approx", "≠": r"\neq", "≤": r"\leq", "≥": r"\geq",
    "∞": r"\infty", "→": r"\rightarrow", "⇒": r"\Rightarrow",
    "⟶": r"\longrightarrow", "∝": r"\propto", "∑": r"\sum",
    "∫": r"\int", "∂": r"\partial", "∇": r"\nabla", "∈": r"\in",
    "∉": r"\notin", "⊂": r"\subset", "⊃": r"\supset", "∪": r"\cup",
    "∩": r"\cap", "∅": r"\emptyset", "∀": r"\forall", "∃": r"\exists",
    "∴": r"\therefore", "∵": r"\because", "∼": r"\sim", "≅": r"\cong",
    "≡": r"\equiv", "⊥": r"\perp", "∥": r"\parallel", "∠": r"\angle",
    "△": r"\triangle", "□": r"\square", "○": r"\circ", "·": r"\cdot",
    "−": "-", "–": "-", "—": "-",
}
_SYMBOL_MAP = {**_GREEK, **_SYMBOLS}

# Characters that mark a token as math.  ``-``, ``|``, ``%``, ``&``, ``#``,
# ``*``, ``:``, ``;``, ``,`` and ``.`` are deliberately absent: they are
# common in ordinary prose, book codes (``Is-763``), Markdown tables and
# headings, and must not trigger math wrapping on their own.
_MATH_MARKERS = set(_SUB_CHARS + _SUP_CHARS + "".join(_SYMBOL_MAP)
                    + "√°′″/=_+<>^∑∫∂∇")
_ATOM_CHARS = set(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    + _SUB_CHARS + _SUP_CHARS + "".join(_SYMBOL_MAP) + "^_"
)
_BANGLA = re.compile(r"[\u0980-\u09ff]")
# Spans that texify must never touch: existing KaTeX, code, HTML tags,
# Markdown images/links and embedded figures.
_PROTECTED = re.compile(
    r"(?P<display>\$\$[\s\S]+?\$\$)"
    r"|(?P<paren>\\\(.+?\\\))"
    r"|(?P<bracket>\\\[[\s\S]+?\\\])"
    r"|(?P<inline>(?<!\\)\$[^$\n]+?(?<!\\)\$)"
    r"|(?P<fence>```[\s\S]+?```)"
    r"|(?P<code>`[^`\n]+?`)"
    r"|(?P<image>!\[[^\]]*\]\([^)]*\))"
    r"|(?P<link>\[[^\]]*\]\([^)]*\))"
    r"|(?P<data>data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+)"
    r"|(?P<tag></?[A-Za-z][^>\n]*>)",
    re.DOTALL,
)
_TRAILING_PUNCT = ".,;:!?।\"'”’"
_LEADING_PUNCT = "\"'“‘"


def _matching_paren(text: str, start: int) -> int:
    """Index of the ``)`` matching the ``(`` at *start*, or -1."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _matching_brace(text: str, start: int) -> int:
    """Index of the ``}`` matching the ``{`` at *start*, or -1."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _atom_left(text: str, slash: int) -> tuple[int, str]:
    """``(start, atom)`` for the atom immediately left of ``text[slash]``."""
    end = slash
    if end == 0:
        return 0, ""
    if text[end - 1] == ")":
        start = text.rfind("(", 0, end)
        # Walk back over nested parens to the true opening bracket.
        depth = 0
        i = end - 1
        while i >= 0:
            if text[i] == ")":
                depth += 1
            elif text[i] == "(":
                depth -= 1
                if depth == 0:
                    start = i
                    break
            i -= 1
        else:
            start = 0
        return start, text[start:end]
    if text[end - 1] == "}":
        # A previous \frac{...}{...} (or _{...}/^{...}) is one atom.
        i = end - 1
        depth = 0
        while i >= 0:
            if text[i] == "}":
                depth += 1
            elif text[i] == "{":
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        if i < 0:
            return end, ""
        # Include a preceding _{...}/^{...} or \command{...}{...} group.
        j = i
        while j >= 2 and text[j - 1] in "_^":
            j -= 2
            if j >= 1 and text[j - 1] == "}":
                k = j - 1
                depth = 0
                while k >= 0:
                    if text[k] == "}":
                        depth += 1
                    elif text[k] == "{":
                        depth -= 1
                        if depth == 0:
                            break
                    k -= 1
                j = k
            break
        # Include \frac / \sqrt command name if present.
        m = re.search(r"\\[A-Za-z]+$", text[:j])
        if m:
            j = m.start()
        return j, text[j:end]
    start = end
    while start > 0 and text[start - 1] in _ATOM_CHARS:
        # ``^x`` / ``_x`` belong to the preceding atom (x^2, H_2).
        if text[start - 1] in "^_" and start >= 2:
            start -= 2
            if start > 0 and text[start - 1] == "{":
                pass
            continue
        start -= 1
    # Absorb a trailing ^{...} / _{...} group (already-braced scripts).
    return start, text[start:end]


def _atom_right(text: str, slash: int) -> tuple[int, str]:
    """``(end, atom)`` for the atom immediately right of ``text[slash]``."""
    start = slash + 1
    if start >= len(text):
        return start, ""
    if text[start] == "(":
        close = _matching_paren(text, start)
        end = close + 1 if close != -1 else len(text)
        return end, text[start:end]
    if text[start] == "\\":
        m = re.match(r"\\[A-Za-z]+", text[start:])
        if not m:
            return start, ""
        end = start + m.end()
        for _ in range(2):
            if end < len(text) and text[end] == "{":
                close = _matching_brace(text, end)
                end = close + 1 if close != -1 else len(text)
            else:
                break
        return end, text[start:end]
    end = start
    while end < len(text) and text[end] in _ATOM_CHARS:
        if text[end] in "^_" and end + 1 < len(text):
            if text[end + 1] == "{":
                close = _matching_brace(text, end + 1)
                end = close + 1 if close != -1 else len(text)
            else:
                end += 2
            continue
        end += 1
    return end, text[start:end]


def _strip_outer_parens(atom: str) -> str:
    atom = atom.strip()
    if len(atom) >= 2 and atom[0] == "(" and atom[-1] == ")":
        if _matching_paren(atom, 0) == len(atom) - 1:
            return atom[1:-1]
    return atom


def _convert_fractions(text: str) -> str:
    """``a/b`` -> ``\\frac{a}{b}`` (left-associative, paren-aware)."""
    while "/" in text:
        slash = text.find("/")
        left_start, left = _atom_left(text, slash)
        right_end, right = _atom_right(text, slash)
        if not left or not right:
            break
        left = _strip_outer_parens(left)
        right = _strip_outer_parens(right)
        text = text[:left_start] + r"\frac{" + left + "}{" + right + "}" + text[right_end:]
    return text


def _convert_radicals(text: str) -> str:
    """``√(x)`` / ``√x`` -> ``\\sqrt{x}`` (radicand converted recursively)."""
    while "√" in text:
        pos = text.find("√")
        if pos + 1 < len(text) and text[pos + 1] == "(":
            close = _matching_paren(text, pos + 1)
            if close == -1:
                break
            inner = _math_inner(text[pos + 2:close])
            text = text[:pos] + r"\sqrt{" + inner + "}" + text[close + 1:]
        else:
            end, atom = _atom_right(text, pos)
            if not atom:
                text = text[:pos] + r"\sqrt" + text[pos + 1:]
                break
            inner = _math_inner(atom)
            text = text[:pos] + r"\sqrt{" + inner + "}" + text[end:]
    return text


def _convert_scripts_and_symbols(text: str) -> str:
    """Unicode sub/superscripts, Greek letters and symbols -> LaTeX."""
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in _SUB_MAP:
            j = i
            while j < len(text) and text[j] in _SUB_MAP:
                j += 1
            out.append("_{" + "".join(_SUB_MAP[c] for c in text[i:j]) + "}")
            i = j
        elif ch in _SUP_MAP:
            j = i
            while j < len(text) and text[j] in _SUP_MAP:
                j += 1
            out.append("^{" + "".join(_SUP_MAP[c] for c in text[i:j]) + "}")
            i = j
        elif ch in _SYMBOL_MAP:
            out.append(_SYMBOL_MAP[ch])
            i += 1
        elif ch == "′":
            out.append("'")
            i += 1
        elif ch == "″":
            out.append("''")
            i += 1
        elif ch == "°":
            out.append(r"^\circ")
            i += 1
        elif ch == "√":
            out.append(r"\sqrt")
            i += 1
        else:
            out.append(ch)
            i += 1
    text = "".join(out)
    # Normalise bare user-typed scripts: x^2 -> x^{2}, x_2 -> x_{2}.
    # Already-braced ^{...} / _{...} (including those just inserted) are
    # left alone because they are followed by "{".
    text = re.sub(r"\^([A-Za-z0-9])(?![A-Za-z0-9{])", r"^{\1}", text)
    text = re.sub(r"_([A-Za-z0-9])(?![A-Za-z0-9{])", r"_{\1}", text)
    text = re.sub(r"\^([A-Za-z0-9])(?=[A-Za-z0-9])", r"^{\1}", text)
    text = re.sub(r"_([A-Za-z0-9])(?=[A-Za-z0-9])", r"_{\1}", text)
    return text


def _math_inner(text: str) -> str:
    """Convert one math expression (no ``$`` wrapping) to LaTeX."""
    text = _convert_radicals(text)
    text = _convert_fractions(text)
    return _convert_scripts_and_symbols(text)


def _is_math_token(core: str) -> bool:
    if not core or _BANGLA.search(core):
        return False
    if any(ch in _MATH_MARKERS for ch in core):
        return True
    # Digit+letter blends such as 2x, H2O, CO2 (no Unicode marker needed).
    if re.fullmatch(r"[A-Za-z0-9()]+", core) and re.search(r"[0-9]", core) \
            and re.search(r"[A-Za-z]", core):
        return True
    return False


def _texify_plain(segment: str) -> str:
    """Texify one plain (unprotected) segment, preserving whitespace."""
    if not segment:
        return segment
    parts = re.split(r"(\s+)", segment)
    out = []
    for part in parts:
        if not part or part.isspace():
            out.append(part)
            continue
        lead_len = 0
        while lead_len < len(part) and part[lead_len] in _LEADING_PUNCT:
            lead_len += 1
        trail_len = 0
        while trail_len < len(part) - lead_len and part[len(part) - 1 - trail_len] in _TRAILING_PUNCT:
            trail_len += 1
        lead = part[:lead_len]
        core = part[lead_len:len(part) - trail_len if trail_len else len(part)]
        trail = part[len(part) - trail_len:] if trail_len else ""
        if _is_math_token(core):
            out.append(lead + "$" + _math_inner(core) + "$" + trail)
        else:
            out.append(part)
    return "".join(out)


def texify(text: str) -> str:
    """Convert plain/Unicode math in *text* to KaTeX Markdown.

    Already-KaTeX spans, code, HTML tags, Markdown images/links and
    embedded figures are preserved verbatim.  Bangla and ordinary
    English words are left untouched.
    """
    if not text:
        return text
    out: list[str] = []
    pos = 0
    for match in _PROTECTED.finditer(text):
        if match.start() > pos:
            out.append(_texify_plain(text[pos:match.start()]))
        out.append(match.group(0))
        pos = match.end()
    out.append(_texify_plain(text[pos:]))
    return "".join(out)


# Backwards-compatible alias (the converter historically called this texify).
to_katex = texify
