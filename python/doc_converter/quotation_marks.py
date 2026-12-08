"""Straight-to-curly quotation marks decided from context, not from position.

Chinese prose frequently carries ASCII ``"`` because a template, a keyboard or
an editing tool supplied it, while the printed convention is ``“”`` and ``‘’``.
Rewriting every straight mark blindly breaks code, paths, HTML attributes,
measurements and JSON, so each mark competes between "this opens a phrase" and
"this is a literal symbol", and only the marks that a partner proves are
converted. Text outside the accepted pairs stays byte-for-byte as written.

The pure-text decision lives in :func:`resolve_quotation_marks`. Markdown adds
:func:`resolve_markdown_quotation_marks`, which shields fenced code, inline
code, link destinations and HTML tags before the same decision runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_QUOTE_PAIRS = (('"', "“", "”"), ("'", "‘", "’"))
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_OPENING_CONTEXT = frozenset(" \t\u3000\u00a0（(〔【[「『《〈<{［｛") | frozenset("，。；：！？、,;:!?…—·．")
_CLOSING_CONTEXT = frozenset(" \t\u3000\u00a0）)〕】]」』》〉>}］｝") | frozenset("，。；：！？、,;:!?…—·．\"'")
# Characters that betray a key/value pair, an expression or a path rather than prose.
_CODE_HINT = frozenset("{}[]=<>;$_#|%&")
_CODE_SEPARATORS = frozenset("=:,{}[]()<>")
_IDENTIFIER = re.compile(r"[\w.\-/]+")
_VERSION_LIKE = re.compile(r"\d+(?:\.\d+)+")
_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_KEY_VALUE = re.compile(r"^[\w.\-]+[:.=][\w.%\-]*$")


@dataclass(frozen=True)
class QuoteMark:
    """One straight mark and the decision taken on it."""

    index: int
    straight: str
    curly: str
    kind: str  # opening | closing | literal
    reason: str
    line: int = 0


@dataclass(frozen=True)
class QuoteResolution:
    """The rewritten text plus every decision, for the audit report."""

    text: str
    marks: tuple[QuoteMark, ...] = field(default=())

    @property
    def converted(self) -> int:
        return sum(1 for mark in self.marks if mark.kind != "literal")

    @property
    def report(self) -> dict[str, Any]:
        return {
            "converted": self.converted,
            "kept_literal": sum(1 for mark in self.marks if mark.kind == "literal"),
            "marks": [
                {"line": mark.line, "index": mark.index, "straight": mark.straight,
                 "curly": mark.curly, "kind": mark.kind, "reason": mark.reason}
                for mark in self.marks
            ],
        }


def has_straight_quotes(text: str) -> bool:
    """Return whether any straight quotation mark is present at all."""

    return '"' in text or "'" in text


def resolve_quotation_marks(text: str) -> QuoteResolution:
    """Decide each straight quotation mark and rewrite only the accepted pairs."""

    if not has_straight_quotes(text):
        return QuoteResolution(text)
    characters = list(text)
    marks: list[QuoteMark] = []
    for straight, opening, closing in _QUOTE_PAIRS:
        for index, kind, reason in _decide_marks(text, straight):
            if kind == "opening":
                characters[index] = opening
            elif kind == "closing":
                characters[index] = closing
            marks.append(QuoteMark(index=index, straight=straight,
                                   curly=characters[index], kind=kind, reason=reason))
    marks.sort(key=lambda mark: mark.index)
    return QuoteResolution("".join(characters), tuple(marks))


def _decide_marks(text: str, straight: str) -> list[tuple[int, str, str]]:
    """Pair one mark family left to right, leaving unmatched marks untouched."""

    decided: dict[int, tuple[str, str]] = {}
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    for index, character in enumerate(text):
        if character != straight:
            continue
        before = text[index - 1] if index else ""
        after = text[index + 1] if index + 1 < len(text) else ""
        if _is_literal_symbol(before, after, straight):
            decided[index] = ("literal", "像撇号、度量符号或代码键名，保留原样")
            continue
        if _opens(before) and not _closes(after):
            stack.append(index)
            decided[index] = ("opening", "左侧是边界，此处开启引用")
        elif _closes(after) and not _opens(before):
            if stack:
                pairs.append((stack.pop(), index))
                decided[index] = ("closing", "右侧是边界，此处闭合引用")
            else:
                decided[index] = ("literal", "缺少配对的开引号，保留原样")
        elif stack:
            pairs.append((stack.pop(), index))
            decided[index] = ("closing", "前一引号尚未闭合，此处闭合引用")
        else:
            stack.append(index)
            decided[index] = ("opening", "无待闭合引号，此处开启引用")
    for leftover in stack:
        decided[leftover] = ("literal", "引号始终未闭合，保留原样")
    for start, end in pairs:
        if _pair_is_code(text, start, end):
            decided[start] = ("literal", "引号内是代码、路径或键值，保留原样")
            decided[end] = ("literal", "引号内是代码、路径或键值，保留原样")
    return [(index, kind, reason) for index, (kind, reason) in decided.items()]


def _opens(before: str) -> bool:
    return not before or before in _OPENING_CONTEXT


def _closes(after: str) -> bool:
    return not after or after in _CLOSING_CONTEXT


def _is_literal_symbol(before: str, after: str, straight: str) -> bool:
    """Rules that identify a mark as punctuation of something other than prose."""

    if straight == '"':
        # 5" 或 50"：数字之后的引号是英寸或尺寸符号。
        if before.isdigit() and (not after or after in " \t）)】]，。；：！？、"):
            return True
        # style="…"、{"key": …}：赋值号之后的引号属于代码语法。
        return before in _CODE_SEPARATORS and not _is_cjk(before)
    # 英文撇号与所有格：don't、workers' tools。
    if before and after and before.isascii() and after.isascii() \
            and before.isalnum() and after.isalnum():
        return True
    return after.isdigit() and before.isascii() and not before.isalpha()


def _is_cjk(character: str) -> bool:
    return bool(character) and bool(_CJK.search(character))


def _pair_is_code(text: str, start: int, end: int) -> bool:
    """A matched pair stays straight when its content is code, a path or a key."""

    content = text[start + 1:end]
    before = text[start - 1] if start else ""
    after = text[end + 1] if end + 1 < len(text) else ""
    if "://" in content or "\\" in content or _DRIVE_PATH.match(content):
        return True
    if _VERSION_LIKE.fullmatch(content):
        return True
    if _is_cjk(content):
        return False
    if any(character in _CODE_HINT for character in content):
        return True
    if _KEY_VALUE.fullmatch(content):
        return True
    if _IDENTIFIER.fullmatch(content) and re.search(r"[_./]", content):
        return True
    # JSON 的键和值：无中文且紧邻结构标点。
    return bool(before in "=:,{" or after in ":,}]")


# --------------------------------------------------------------------------- #
# Markdown protection
# --------------------------------------------------------------------------- #

_FENCE = re.compile(r"^(\s{0,3})(`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)*?\1")
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_LINK_DESTINATION = re.compile(r"\]\(([^)]*)\)")
_REFERENCE_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(\S+)")
_FRONT_MATTER_FENCE = ("---", "...")


@dataclass(frozen=True)
class MarkdownQuoteResult:
    """Markdown with converted prose quotes and its audit payload."""

    markdown: str
    resolution: QuoteResolution
    skipped_blocks: int = 0

    @property
    def report(self) -> dict[str, Any]:
        payload = dict(self.resolution.report)
        payload["skipped_blocks"] = self.skipped_blocks
        return payload


def resolve_markdown_quotation_marks(markdown: str) -> MarkdownQuoteResult:
    """Convert quotation marks in prose only; code, URLs and tags are shielded."""

    lines = markdown.splitlines()
    skipped = _protected_line_flags(lines)
    decisions: list[QuoteMark] = []
    output: list[str] = []
    skipped_blocks = 0
    for number, (line, protected) in enumerate(zip(lines, skipped, strict=True), start=1):
        if protected:
            skipped_blocks += 1
            output.append(line)
            continue
        if not has_straight_quotes(line):
            output.append(line)
            continue
        resolved = _resolve_line(line, number)
        decisions.extend(resolved.marks)
        output.append(resolved.text)
    rewritten = "\n".join(output)
    if markdown.endswith("\n"):
        rewritten += "\n"
    return MarkdownQuoteResult(
        markdown=rewritten,
        resolution=QuoteResolution(rewritten, tuple(decisions)),
        skipped_blocks=skipped_blocks,
    )


def _protected_line_flags(lines: list[str]) -> list[bool]:
    """Mask fenced blocks, indented code and a leading Front Matter block."""

    flags: list[bool] = []
    fence: str | None = None
    in_front_matter = False
    index = 0
    if lines and lines[0].strip() in _FRONT_MATTER_FENCE:
        in_front_matter = True
    for line in lines:
        stripped = line.strip()
        if in_front_matter:
            flags.append(True)
            if index and stripped in _FRONT_MATTER_FENCE:
                in_front_matter = False
            index += 1
            continue
        match = _FENCE.match(line)
        if fence is not None:
            flags.append(True)
            if match and match.group(2).startswith(fence):
                fence = None
            index += 1
            continue
        if match:
            fence = match.group(2)[0] * 3
            flags.append(True)
        elif line.startswith(("    ", "\t")):
            flags.append(True)
        else:
            flags.append(False)
        index += 1
    return flags


def _resolve_line(line: str, number: int = 0) -> QuoteResolution:
    spans = _protected_spans(line)
    if not spans:
        resolved = resolve_quotation_marks(line)
        return QuoteResolution(resolved.text, tuple(
            QuoteMark(index=mark.index, straight=mark.straight, curly=mark.curly,
                      kind=mark.kind, reason=mark.reason, line=number)
            for mark in resolved.marks
        ))
    shielded = list(line)
    for start, end in spans:
        for index in range(start, end):
            shielded[index] = "\u0000"
    resolved = resolve_quotation_marks("".join(shielded))
    restored = list(resolved.text)
    for start, end in spans:
        for index in range(start, end):
            restored[index] = line[index]
    marks = tuple(QuoteMark(index=mark.index, straight=mark.straight,
                            curly=restored[mark.index], kind=mark.kind,
                            reason=mark.reason, line=number)
                  for mark in resolved.marks)
    return QuoteResolution("".join(restored), marks)


def _protected_spans(line: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern in (_INLINE_CODE, _HTML_TAG):
        spans.extend(match.span() for match in pattern.finditer(line))
    for match in _LINK_DESTINATION.finditer(line):
        spans.append((match.start(1), match.end(1)))
    reference = _REFERENCE_DEFINITION.match(line)
    if reference:
        spans.append((reference.start(1), reference.end(1)))
    return spans