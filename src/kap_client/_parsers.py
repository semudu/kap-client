"""HTML and Next.js RSC payload parsers for KAP pages and disclosure exports."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any

from ._endpoints import FILE_DOWNLOAD_URL
from ._models import FundDocument, FundSummary

_NEXT_F_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[\d+,\s*"(.*?)"\]\)')
_RSC_T_CHUNK_RE = re.compile(r"(?<![0-9a-zA-Z:])([0-9a-f]{1,4}):T([0-9a-f]+),")
_RSC_REF_RE = re.compile(r"^\$([0-9a-f]{1,4})$")
_IGNORED_EXPORT_TAGS = frozenset({"style", "script", "title", "xml", "head"})


def extract_rsc_payload(html: str) -> str:
    """Concatenate decoded Next.js ``self.__next_f.push`` stream chunks from HTML."""
    chunks: list[str] = []
    for match in _NEXT_F_PUSH_RE.finditer(html):
        escaped = match.group(1)
        try:
            decoded = json.loads(f'"{escaped}"')
        except (ValueError, TypeError):
            continue
        if isinstance(decoded, str):
            chunks.append(decoded)
    return "".join(chunks)


def parse_rsc_text_chunks(payload: str) -> dict[str, str]:
    """Parse Next.js Flight ``<id>:T<hex_byte_len>,<utf8_text>`` text chunks."""
    chunks: dict[str, str] = {}
    for match in _RSC_T_CHUNK_RE.finditer(payload):
        chunk_id = match.group(1)
        byte_len = int(match.group(2), 16)
        rest_bytes = payload[match.end() :].encode("utf-8")
        chunks[chunk_id] = rest_bytes[:byte_len].decode("utf-8", errors="replace")
    return chunks


def resolve_rsc_refs(obj: Any, text_chunks: dict[str, str]) -> Any:
    """Recursively replace exact ``$<hex_id>`` strings using parsed RSC text chunks."""
    if isinstance(obj, str):
        ref_match = _RSC_REF_RE.match(obj)
        if ref_match and ref_match.group(1) in text_chunks:
            return text_chunks[ref_match.group(1)]
        return obj
    if isinstance(obj, list):
        return [resolve_rsc_refs(item, text_chunks) for item in obj]
    if isinstance(obj, dict):
        return {k: resolve_rsc_refs(v, text_chunks) for k, v in obj.items()}
    return obj


def _extract_balanced_json_object(payload: str, start_brace: int) -> str | None:
    """Return the JSON object substring starting at *start_brace*, or ``None``."""
    if start_brace < 0 or start_brace >= len(payload) or payload[start_brace] != "{":
        return None
    brace_count = 0
    in_string = False
    escape = False
    for idx in range(start_brace, len(payload)):
        char = payload[idx]
        if escape:
            escape = False
            continue
        if char == "\\":
            escape = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if not in_string:
            if char == "{":
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0:
                    return payload[start_brace : idx + 1]
    return None


def parse_fund_general_info_from_html(html: str) -> dict[str, Any]:
    """Parse general fund info items from KAP HTML, resolving Next.js RSC ``T``-chunks."""
    full_payload = extract_rsc_payload(html)
    text_chunks = parse_rsc_text_chunks(full_payload)
    results: dict[str, Any] = {}

    idx = 0
    while True:
        idx = full_payload.find('"itemName":', idx)
        if idx == -1:
            break
        start_brace = full_payload.rfind("{", 0, idx)
        if start_brace != -1:
            json_str = _extract_balanced_json_object(full_payload, start_brace)
            if json_str is not None:
                try:
                    obj = json.loads(json_str)
                except ValueError:
                    obj = None
                if isinstance(obj, dict) and "itemName" in obj and "value" in obj:
                    resolved = resolve_rsc_refs(obj, text_chunks)
                    name = str(resolved["itemName"]).strip()
                    results[name] = resolved
        idx += 11

    return results


def parse_fund_summary_from_html(html: str, permalink: str) -> FundSummary:
    """Parse fund metadata and pinned official documents from KAP ``/fon-bilgileri/ozet/``."""
    payload = extract_rsc_payload(html)

    # 1. Extract fundDocuments map
    documents: dict[str, list[FundDocument]] = {}
    doc_anchor = payload.find('"fundDocuments":{')
    if doc_anchor != -1:
        brace_idx = payload.find("{", doc_anchor)
        doc_json = _extract_balanced_json_object(payload, brace_idx)
        if doc_json is not None:
            try:
                raw_docs = json.loads(doc_json)
            except ValueError:
                raw_docs = None
            if isinstance(raw_docs, dict):
                for doc_type, items in raw_docs.items():
                    if not isinstance(items, list):
                        continue
                    parsed_docs: list[FundDocument] = []
                    for entry in items:
                        if not isinstance(entry, dict):
                            continue
                        file_oid = str(entry.get("fileOid") or "")
                        disc_raw = entry.get("disclosureIndex")
                        disc_idx = (
                            int(disc_raw)
                            if isinstance(disc_raw, (int, str)) and str(disc_raw).isdigit()
                            else None
                        )
                        parsed_docs.append(
                            FundDocument(
                                doc_type=str(doc_type),
                                file_oid=file_oid,
                                disclosure_index=disc_idx,
                                filename=str(entry.get("fileName") or ""),
                                extension=str(entry.get("extension") or ""),
                                url=f"{FILE_DOWNLOAD_URL}/{file_oid}" if file_oid else "",
                            )
                        )
                    documents[str(doc_type)] = parsed_docs

    # 2. Extract fund metadata object nearest to fundDocuments containing fundCode & fundName
    meta: dict[str, Any] = {}
    search_end = doc_anchor if doc_anchor != -1 else len(payload)
    code_anchor = payload.rfind('"fundCode":', 0, search_end)
    if code_anchor == -1:
        code_anchor = payload.find('"fundCode":')
    if code_anchor != -1:
        start_brace = payload.rfind("{", 0, code_anchor)
        meta_json = _extract_balanced_json_object(payload, start_brace)
        if meta_json is not None:
            try:
                raw_meta = json.loads(meta_json)
            except ValueError:
                raw_meta = None
            if isinstance(raw_meta, dict) and "fundCode" in raw_meta and "fundName" in raw_meta:
                meta = raw_meta

    fund_state = str(meta.get("fundState") or "").strip().upper()
    is_active = fund_state != "T" if fund_state else True

    return FundSummary(
        oid=str(meta.get("objId") or meta.get("fundOid") or ""),
        fund_code=str(meta.get("fundCode") or ""),
        fund_name=str(meta.get("fundName") or ""),
        fund_type=str(meta.get("fundType") or ""),
        founder_title=str(meta.get("title") or ""),
        founder_oid=str(meta.get("mkkMemberOid") or ""),
        is_active=is_active,
        permalink=permalink,
        documents=documents,
    )


class _ExportTableFrame:
    """Internal parser frame for nested HTML tables in KAP Excel exports."""

    def __init__(self, *, nested_in_cell: bool) -> None:
        self.nested_in_cell = nested_in_cell
        self.rows: list[list[str]] = []
        self.cur_row: list[str] | None = None
        self.cur_cell_parts: list[str] | None = None


class _ExportTablesParser(HTMLParser):
    """Parse KAP ``/api/notification/export/excel/{index}`` HTML into clean tables.

    KAP wraps field labels inside nested single-row ``<table>`` elements inside
    the first ``<td>`` of an outer row.  Folding single-row nested tables back
    into their parent cell preserves ``[label, value]`` pairing while keeping
    genuine multi-row nested tables as standalone tables.
    """

    def __init__(self) -> None:
        super().__init__()
        self._ignored_depth = 0
        self._stack: list[_ExportTableFrame] = []
        self.tables: list[list[list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _IGNORED_EXPORT_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return
        if t == "table":
            nested_in_cell = bool(self._stack and self._stack[-1].cur_cell_parts is not None)
            self._stack.append(_ExportTableFrame(nested_in_cell=nested_in_cell))
        elif t == "tr" and self._stack:
            self._stack[-1].cur_row = []
        elif t in ("td", "th") and self._stack and self._stack[-1].cur_row is not None:
            self._stack[-1].cur_cell_parts = []
        elif t == "br" and self._stack and self._stack[-1].cur_cell_parts is not None:
            self._stack[-1].cur_cell_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _IGNORED_EXPORT_TAGS:
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return
        if self._ignored_depth > 0 or not self._stack:
            return

        if t in ("td", "th"):
            frame = self._stack[-1]
            if frame.cur_cell_parts is not None and frame.cur_row is not None:
                text = " ".join("".join(frame.cur_cell_parts).split())
                frame.cur_row.append(text)
                frame.cur_cell_parts = None
        elif t == "tr":
            frame = self._stack[-1]
            if frame.cur_row is not None:
                row = frame.cur_row
                while row and not row[-1]:
                    row.pop()
                if any(row):
                    frame.rows.append(row)
                frame.cur_row = None
        elif t == "table":
            frame = self._stack.pop()
            if not frame.rows:
                return
            if frame.nested_in_cell and len(frame.rows) == 1 and self._stack:
                parent_cell = self._stack[-1].cur_cell_parts
                if parent_cell is not None:
                    folded = " ".join(c for c in frame.rows[0] if c)
                    if folded:
                        parent_cell.append(f" {folded} ")
                    return
            self.tables.append(frame.rows)

    def handle_data(self, data: str) -> None:
        if self._ignored_depth > 0 or not self._stack:
            return
        cur_cell = self._stack[-1].cur_cell_parts
        if cur_cell is not None:
            cur_cell.append(data)


def parse_disclosure_export_tables(html: str) -> list[list[list[str]]]:
    """Parse KAP ``/api/notification/export/excel/{index}`` HTML into structured tables."""
    parser = _ExportTablesParser()
    parser.feed(html)
    return parser.tables


def extract_disclosure_export_text(html: str) -> str:
    """Format parsed KAP export HTML tables as clean ``" | "``-delimited plain text."""
    tables = parse_disclosure_export_tables(html)
    if not tables:
        return ""
    blocks: list[str] = []
    for tbl in tables:
        lines = [" | ".join(cell for cell in row) for row in tbl if any(row)]
        if lines:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
