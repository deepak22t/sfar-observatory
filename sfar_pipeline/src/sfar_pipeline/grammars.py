"""Zero-regex formal Context-Free Grammars (Lark) and token parsers for CAG SFARs."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from lark import Lark, Token, Tree, UnexpectedInput

# ---------------------------------------------------------------------------
# 1. Indian Number / Currency / Missing Marker Grammar (Pure Zero-Regex Lark)
# ---------------------------------------------------------------------------
# Named terminals ensure Lark keeps punctuation in the parse tree.
_NUMBER_GRAMMAR_PURE = r"""
    start: missing | signed_number
    missing: DASH | NIL_WORD | NA_WORD
    DASH: "-" | "–" | "—" | "--"
    NIL_WORD: "Nil" | "NIL" | "nil"
    NA_WORD: "NA" | "N.A." | "N/A"

    signed_number: prefix_sign? currency? core_number suffix_unit?
    prefix_sign: PAREN_MINUS | PAREN_PLUS | MINUS_CH | PLUS_CH
    PAREN_MINUS: "(-)"
    PAREN_PLUS: "(+)"
    MINUS_CH: "-" | "−"
    PLUS_CH: "+"
    currency: "₹" | "Rs." | "Rs" | "INR"
    core_number: DIGITS (COMMA DIGITS)* (DOT DIGITS)?
    COMMA: ","
    DOT: "."
    suffix_unit: "%" | "per cent"
    DIGITS: "0".."9"+
    %import common.WS
    %ignore WS
"""

_CAPTION_GRAMMAR = r"""
    start: kind sep? code_part title_sep? title?
    kind: KIND_WORD
    KIND_WORD: "Table" | "TABLE" | "Appendix" | "APPENDIX" | "Chart" | "CHART" | "Statement" | "STATEMENT"
    sep: DOT | DASH
    code_part: DIGITS (DOT DIGITS)* sub_tag?
    sub_tag: LPAREN LETTER RPAREN | DASH LETTER | LETTER
    title_sep: COLON | DASH
    title: TITLE_WORD+
    DOT: "."
    DASH: "-"
    COLON: ":"
    LPAREN: "("
    RPAREN: ")"
    DIGITS: "0".."9"+
    LETTER: "a".."z" | "A".."Z"
    TITLE_START: "a".."z" | "A".."Z" | "₹" | "(" | "[" | "\"" | "'" | "-" | "–" | "&" | "/"
    TITLE_REST: "!".."~" | "–" | "—" | "‘" | "’" | "“" | "”" | "₹" | "à" | "á" | "é"
    TITLE_WORD: TITLE_START TITLE_REST* | DIGITS TITLE_REST*
    %import common.WS_INLINE
    %ignore WS_INLINE
"""

_SECTION_GRAMMAR = r"""
    start: section_no DOT? title
    section_no: DIGITS DOT DIGITS (DOT DIGITS)* sub_tag?
    sub_tag: LPAREN LETTER RPAREN | DOT LETTER
    title: TITLE_FIRST_WORD TITLE_WORD*
    DOT: "."
    LPAREN: "("
    RPAREN: ")"
    DIGITS: "0".."9"+
    LETTER: "a".."z" | "A".."Z"
    TITLE_START: "a".."z" | "A".."Z" | "₹" | "(" | "[" | "\"" | "'" | "-" | "–" | "&" | "/"
    TITLE_REST: "!".."~" | "–" | "—" | "‘" | "’" | "“" | "”" | "₹" | "à" | "á" | "é"
    TITLE_FIRST_WORD: TITLE_START TITLE_REST* | DIGITS LETTER+ TITLE_REST*
    TITLE_WORD: TITLE_START TITLE_REST* | DIGITS TITLE_REST*
    %import common.WS_INLINE
    %ignore WS_INLINE
"""

_UNIT_GRAMMAR = r"""
    start: "("? unit_phrase ")"?
    unit_phrase: rupee_crore | rupee_lakh | rupee_raw | percent_unit | count_unit
    rupee_crore: ("₹" | "Rs." | "Rs" | "Amount")? ("in")? ("crore" | "crores" | "Cr." | "Cr")
    rupee_lakh: ("₹" | "Rs." | "Rs" | "Amount")? ("in")? ("lakh" | "lakhs" | "Lakh")
    rupee_raw: ("Amount" "in")? ("₹" | "Rs." | "Rupees") | "₹"
    percent_unit: ("in")? ("per cent" | "percent" | "%")
    count_unit: ("in")? ("number" | "numbers" | "nos." | "Nos." | "count")
    %import common.WS
    %ignore WS
"""

_HOA_GRAMMAR = r"""
    start: major_head (sep segment)*
    major_head: D4
    segment: ALNUM+
    sep: "-" | "."
    D4: "0".."9" "0".."9" "0".."9" "0".."9"
    ALNUM: "0".."9" | "A".."Z" | "a".."z"
    %import common.WS_INLINE
    %ignore WS_INLINE
"""

_PAGE_NUM_GRAMMAR = r"""
    start: arabic | roman
    arabic: DIGITS
    roman: ROMAN_CHAR+
    DIGITS: "0".."9"+
    ROMAN_CHAR: "i" | "v" | "x" | "l" | "I" | "V" | "X" | "L"
    %import common.WS
    %ignore WS
"""


_number_parser = Lark(_NUMBER_GRAMMAR_PURE, parser="earley")
_caption_parser = Lark(_CAPTION_GRAMMAR, parser="earley")
_section_parser = Lark(_SECTION_GRAMMAR, parser="earley")
_unit_parser = Lark(_UNIT_GRAMMAR, parser="earley")
_hoa_parser = Lark(_HOA_GRAMMAR, parser="earley")
_page_parser = Lark(_PAGE_NUM_GRAMMAR, parser="earley")


@dataclass(frozen=True)
class ParsedCaption:
    kind: str  # "Table", "Appendix", "Chart", "Statement"
    code: str  # e.g. "1.6(a)", "2.13"
    title: str


@dataclass(frozen=True)
class ParsedSection:
    chapter_no: str
    section_no: str
    title: str


def _collect_tokens(node: Tree | Token) -> str:
    if isinstance(node, Token):
        return str(node)
    return "".join(_collect_tokens(c) for c in node.children)


def repair_comma_artifact(raw_num: str) -> str:
    """Recover the first valid number when PDF span overlap concatenates two comma numbers (e.g. '1,31,921,31,921' -> '1,31,921')."""
    if "," not in raw_num:
        return raw_num
    int_part, dot, dec_part = raw_num.partition(".")
    groups = int_part.split(",")
    if len(groups) < 4:
        return raw_num
    for idx in range(1, len(groups) - 1):
        # In valid Indian grouping only the final integer group is 3 digits; in International all trailing groups are 3 digits.
        if len(groups[idx]) == 3 and len(groups[idx + 1]) != 3:
            repaired = ",".join(groups[: idx + 1])
            return f"{repaired}{dot}{dec_part}" if dot else repaired
    return raw_num


@lru_cache(maxsize=16384)
def parse_indian_number(raw: str) -> tuple[Optional[float], bool]:
    """Parse an Indian-formatted number or missing marker using a Lark CFG (zero regex).

    Returns (numeric_value, is_missing_marker).
    """
    cleaned = raw.strip()
    if not cleaned:
        return None, True

    # Strip trailing footnote markers like '*' or '(p)' cleanly using character checks
    # Only strip if preceded by a digit or space
    while cleaned and cleaned[-1] in {"*", "#", "^"}:
        cleaned = cleaned[:-1].rstrip()

    if not cleaned:
        return None, True

    # Fast deterministic pre-filter (zero regex) before invoking Earley parser
    if len(cleaned) > 32:
        return None, False
    low_c = cleaned.lower()
    if low_c not in {"nil", "na", "n.a.", "n/a", "-", "–", "—", "--"}:
        if not any(ch.isdigit() for ch in cleaned):
            return None, False
        # Skip Earley CFG parse on descriptive multi-letter prose labels unless unit/currency words appear
        if any(ch.isalpha() for ch in cleaned) and not any(u in low_c for u in ("per cent", "rs", "inr")):
            return None, False

    # Handle parenthesized negative numbers like "(1,234.50)" or "(5.51)" without regex
    paren_negative = False
    if cleaned.startswith("(") and cleaned.endswith(")") and len(cleaned) > 2:
        inner = cleaned[1:-1].strip()
        if inner and (inner[0].isdigit() or inner[0] in {"₹", "-"}):
            cleaned = inner
            paren_negative = True

    try:
        tree = _number_parser.parse(cleaned)
    except UnexpectedInput:
        return None, False

    first = tree.children[0]
    if isinstance(first, Tree) and first.data == "missing":
        return None, True

    sign = -1.0 if paren_negative else 1.0
    num_str = ""
    for child in first.children:
        if isinstance(child, Tree) and child.data == "prefix_sign":
            txt = _collect_tokens(child)
            if "-" in txt or "−" in txt:
                sign = -1.0
        elif isinstance(child, Tree) and child.data == "core_number":
            num_str = repair_comma_artifact(_collect_tokens(child)).replace(",", "")

    if not num_str:
        return None, False
    try:
        return sign * float(num_str), False
    except ValueError:
        return None, False


def parse_caption(line: str) -> Optional[ParsedCaption]:
    """Parse 'Table X.Y: Title', 'Appendix X.Y', or 'Chart X.Y' deterministically (zero regex)."""
    s = " ".join(line.split())
    if not s or len(s) > 260:
        return None
    first_word = s.split(" ", 1)[0].rstrip(".:-").lower()
    if first_word not in {"table", "appendix", "chart", "statement"}:
        return None
    kind = first_word.capitalize()
    rest = s[len(s.split(" ", 1)[0]) :].lstrip()
    while rest and rest[0] in ".:-– ":
        rest = rest[1:].lstrip()
    if not rest:
        return None

    code_token = rest.split(" ", 1)[0].rstrip(":–")
    code_end = len(code_token)
    suffix = rest[code_end:].lstrip()
    if code_token.endswith("("):
        if len(suffix) >= 2 and suffix[0].isalpha() and suffix[1] == ")":
            code_token += suffix[:2]
            code_end = rest.find(")", code_end) + 1
    elif len(suffix) >= 3 and suffix[0] == "(" and suffix[1].isalpha() and suffix[2] == ")":
        code_token += suffix[:3]
        code_end = rest.find(")", code_end) + 1
    code = code_token.rstrip(".")
    if not code or not code[0].isdigit() or not any(char.isdigit() for char in code):
        return None
    if any(not (char.isalnum() or char in ".()-") for char in code):
        return None

    title = rest[code_end:].strip(" :-–.")
    return ParsedCaption(kind=kind, code=code, title=title)


@lru_cache(maxsize=4096)
def parse_section_heading(line: str) -> Optional[ParsedSection]:
    """Parse numbered section heading like '1.2.1 Revenue Receipts' via Lark CFG."""
    s = " ".join(line.split())
    if not s or len(s) > 180 or not s[0].isdigit():
        return None
    first_tok = s.split(" ", 1)[0]
    if "." not in first_tok:
        return None
    try:
        tree = _section_parser.parse(s)
    except UnexpectedInput:
        return None

    section_no = ""
    title = ""
    for child in tree.children:
        if isinstance(child, Tree):
            if child.data == "section_no":
                section_no = _collect_tokens(child)
            elif child.data == "title":
                title = " ".join(_collect_tokens(c) for c in child.children).strip(" :-–.")
    if not section_no or not title or len(title) < 2:
        return None
    # Reject decimal numbers like "1.25 crore" by requiring title to start with a letter
    if not title[0].isalpha():
        return None
    chapter_no = section_no.split(".")[0]
    return ParsedSection(chapter_no=chapter_no, section_no=section_no, title=title)


@lru_cache(maxsize=2048)
def parse_unit_banner(line: str) -> Optional[tuple[str, float]]:
    """Parse unit banner such as '(₹ in crore)' or '(Amount in ₹)' -> (unit_code, multiplier_to_cr)."""
    s = " ".join(line.split())
    if not s or len(s) > 45:
        return None
    low = s.lower()
    if not any(k in low for k in ("crore", "lakh", "per cent", "percent", "%", "₹", "rupees", "rs", "amount", "number", "count", "nos")):
        return None
    try:
        tree = _unit_parser.parse(s)
    except UnexpectedInput:
        return None

    phrase = tree.children[0]
    if not isinstance(phrase, Tree) or not phrase.children:
        return None
    variant = phrase.children[0]
    if not isinstance(variant, Tree):
        return None

    mapping = {
        "rupee_crore": ("INR_crore", 1.0),
        "rupee_lakh": ("INR_lakh", 0.01),
        "rupee_raw": ("INR_rupee", 1e-7),
        "percent_unit": ("percent", 1.0),
        "count_unit": ("count", 1.0),
    }
    return mapping.get(variant.data)


def parse_hoa_code(text: str) -> Optional[tuple[str, str]]:
    """Parse a 4-digit Major Head or full 15-digit Head-of-Account code via Lark CFG."""
    first_token = text.strip().split()[0] if text.strip() else ""
    if not first_token or len(first_token) < 4:
        return None
    try:
        tree = _hoa_parser.parse(first_token)
    except UnexpectedInput:
        return None
    major = _collect_tokens(tree.children[0])
    return major, first_token


def parse_page_number_token(text: str) -> Optional[str]:
    """Validate and return a footer page number (Arabic or Roman, optionally parenthesized)."""
    s = text.strip()
    if s.startswith("(") and s.endswith(")") and len(s) > 2:
        s = s[1:-1].strip()
    if not s or len(s) > 8:
        return None
    try:
        tree = _page_parser.parse(s)
    except UnexpectedInput:
        return None
    node = tree.children[0]
    if isinstance(node, Tree) and node.data == "arabic":
        val = int(_collect_tokens(node))
        return str(val) if 1 <= val <= 1500 else None
    if isinstance(node, Tree) and node.data == "roman":
        rom = _collect_tokens(node).lower()
        # Basic Roman numeral validation (i..ccc)
        valid_romans = {
            "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x",
            "xi", "xii", "xiii", "xiv", "xv", "xvi", "xvii", "xviii", "xix", "xx",
            "xxi", "xxii", "xxiii", "xxiv", "xxv", "xxvi", "xxvii", "xxviii", "xxix", "xxx",
        }
        return rom if rom in valid_romans else None
    return None


def extract_cross_references(text: str) -> dict[str, list[str]]:
    """Extract Table, Appendix, and Paragraph cross-references from prose without regex."""
    tables: list[str] = []
    appendices: list[str] = []
    paragraphs: list[str] = []

    tokens = text.replace("(", " ( ").replace(")", " ) ").split()
    for i, tok in enumerate(tokens[:-1]):
        clean_tok = tok.strip(".,;:()")
        nxt = tokens[i + 1].strip(".,;:()")
        if not nxt or not nxt[0].isdigit():
            continue
        # Validate code shape via Lark section/caption test
        if clean_tok in {"Table", "Tables"} and "." in nxt:
            if nxt not in tables:
                tables.append(nxt)
        elif clean_tok in {"Appendix", "Appendices"} and "." in nxt:
            if nxt not in appendices:
                appendices.append(nxt)
        elif clean_tok in {"Paragraph", "Para", "para"} and "." in nxt:
            if nxt not in paragraphs:
                paragraphs.append(nxt)

    return {
        "tables": tables,
        "appendices": appendices,
        "paragraphs": paragraphs,
    }
