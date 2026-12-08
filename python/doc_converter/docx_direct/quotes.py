"""Straight-to-curly quotation marks inside an existing DOCX package.

The direct path never rebuilds a document from Markdown, so the Markdown-level
shield cannot run here. This module walks the real text nodes instead: each
paragraph's runs are joined, the shared decision in
:mod:`doc_converter.quotation_marks` decides every mark, and only the accepted
marks are written back character for character. Run boundaries, character
styles, bookmarks and field codes are left where they are.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from docx.oxml.ns import qn

from doc_converter.docx_direct.ooxml_patch import (
    parse_xml_payload,
    read_zip_member,
    serialize_xml_payload,
    write_zip_copy,
)
from doc_converter.quotation_marks import has_straight_quotes, resolve_quotation_marks

DOCUMENT_PART = "word/document.xml"
_TEXT_PARTS = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_CODE_STYLE_HINTS = ("code", "preformatted", "源代码", "代码", "等宽")


def rewrite_straight_quotes(source_path: Path, output_path: Path) -> dict[str, Any]:
    """Copy a DOCX while converting the quotation marks its paragraphs prove.

    Returns the audit payload: converted and kept counts plus one record per
    converted mark. A paragraph whose style marks it as code is skipped whole.
    """

    source = Path(source_path)
    with_paths = {name for name in _package_names(source) if _TEXT_PARTS.match(name)}
    replacements: dict[str, bytes] = {}
    report: dict[str, Any] = {
        "converted": 0, "kept_literal": 0, "paragraphs_changed": 0,
        "parts_changed": [], "skipped_code_paragraphs": 0, "marks": [],
    }
    for name in sorted(with_paths):
        payload = read_zip_member(source, name)
        rewritten, part_report = _rewrite_payload(payload, part=name)
        if part_report["converted"]:
            replacements[name] = rewritten
            report["parts_changed"].append(name)
        for key in ("converted", "kept_literal", "paragraphs_changed",
                    "skipped_code_paragraphs"):
            report[key] += part_report[key]
        report["marks"].extend(part_report["marks"])
    write_zip_copy(source, Path(output_path), replacements)
    return report


def _package_names(source: Path) -> list[str]:
    with ZipFile(source) as archive:
        return [info.filename for info in archive.infolist()]


def _rewrite_payload(payload: bytes, *, part: str) -> tuple[bytes, dict[str, Any]]:
    root = parse_xml_payload(payload)
    grouped = _paragraph_text_nodes(root)
    decisions: list[dict[str, Any]] = []
    converted = 0
    kept = 0
    changed = 0
    skipped_code = 0
    for paragraph, nodes in grouped.items():
        joined = "".join(node.text or "" for node in nodes)
        if not has_straight_quotes(joined):
            continue
        if _is_code_paragraph(paragraph):
            skipped_code += 1
            continue
        resolution = resolve_quotation_marks(joined)
        kept += sum(1 for mark in resolution.marks if mark.kind == "literal")
        if resolution.converted == 0:
            continue
        if len(resolution.text) != len(joined):
            raise ValueError("引号改写改变了段落长度，已取消该段落的改写。")
        offset = 0
        for node in nodes:
            length = len(node.text or "")
            node.text = resolution.text[offset:offset + length]
            _preserve_space(node)
            offset += length
        changed += 1
        converted += resolution.converted
        decisions.extend(
            {"part": part, "kind": mark.kind, "curly": mark.curly, "reason": mark.reason}
            for mark in resolution.marks if mark.kind != "literal"
        )
    if not changed:
        return payload, {
            "converted": 0, "kept_literal": kept, "paragraphs_changed": 0,
            "skipped_code_paragraphs": skipped_code, "marks": [],
        }
    return serialize_xml_payload(root), {
        "converted": converted, "kept_literal": kept, "paragraphs_changed": changed,
        "skipped_code_paragraphs": skipped_code, "marks": decisions,
    }


def _paragraph_text_nodes(root: Any) -> dict[Any, list[Any]]:
    """Group every ``w:t`` under the closest owning ``w:p``, in document order."""

    grouped: dict[Any, list[Any]] = {}
    for node in root.findall(".//" + qn("w:t")):
        paragraph = _nearest_paragraph(node)
        if paragraph is not None:
            grouped.setdefault(paragraph, []).append(node)
    return grouped


def _nearest_paragraph(node: Any) -> Any:
    current = node.getparent()
    while current is not None:
        if current.tag == qn("w:p"):
            return current
        current = current.getparent()
    return None


def _is_code_paragraph(paragraph: Any) -> bool:
    style = paragraph.find(qn("w:pPr") + "/" + qn("w:pStyle"))
    if style is None:
        return False
    value = str(style.get(qn("w:val"), "")).casefold()
    return any(hint in value for hint in _CODE_STYLE_HINTS)


def _preserve_space(node: Any) -> None:
    text = node.text or ""
    if text != text.strip():
        node.set(_XML_SPACE, "preserve")