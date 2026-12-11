"""Deterministic, provenance-bearing rendering of supported source originals.

Ranges in map v1 are half-open UTF-8 byte and Unicode codepoint offsets, and
one-based inclusive physical line numbers (LF, CRLF, or CR). Rendered segments
include their explicitly generated final LF; direct sources lose no bytes.
Original locators address the selected asset by digest and native coordinate,
not by a filename, inferred quote, or an unbound parser search.
"""
import csv
from datetime import date, datetime, time, timedelta
import hashlib
from importlib.metadata import version
from io import BytesIO, StringIO
import json
from pathlib import PurePath
import re

from ..contracts import AtlasError
from .source_intake import CanonicalSource, SourceAsset


MAP_VERSION = 1
_DIRECT = "atlas-render:identity-utf8:v1"
_CSV = "atlas-render:csv-identity:v1"
_PDF = "atlas-render:pdf-pypdf-7.3.1:v1"
_DOCX = "atlas-render:docx-python-docx-1.2.0-lxml-6.2.1:v1"
_XLSX = "atlas-render:xlsx-openpyxl-3.1.5-lxml-6.2.1:v1"
_PDF_MIME = "application/pdf"
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_LINE_END = re.compile(r"\r\n|\r|\n")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _fail(reason):
    return AtlasError("source_unrenderable", reason, 422)


def _pin(package, required):
    installed = version(package)
    if installed != required:
        raise _fail(f"unqualified renderer: {package} {installed}, requires {required}")


def _physical_lines(text):
    """Physical lines with exact endings, unlike str.splitlines()."""
    start = 0
    for ending in _LINE_END.finditer(text):
        yield text[start:ending.end()]
        start = ending.end()
    if start < len(text):
        yield text[start:]


class _MappedText:
    def __init__(self, asset, renderer_id):
        self.asset = asset
        self.asset_digest = asset.sha256
        self.renderer_id = renderer_id
        self.parts = []
        self.rows = []
        self.char_pos = self.byte_pos = 0
        self.line = 1

    def append(self, text, locator, *, direct=False):
        data = text.encode("utf-8")
        end_char = self.char_pos + len(text)
        end_byte = self.byte_pos + len(data)
        endings = len(_LINE_END.findall(text))
        end_line = self.line + endings - int(text.endswith(("\r", "\n")))
        if direct:
            if data != self.asset.raw[self.byte_pos:end_byte]:
                raise _fail("direct original byte range does not match")
            locator = {**locator, "byte_start": self.byte_pos, "byte_end": end_byte}
        self.rows.append({
            "map_version": MAP_VERSION,
            "original_sha256": self.asset_digest,
            "original_name": self.asset.name,
            "original_media_type": self.asset.media_type,
            "renderer_id": self.renderer_id,
            "original_locator": locator,
            "canonical_char_start": self.char_pos,
            "canonical_char_end": end_char,
            "canonical_byte_start": self.byte_pos,
            "canonical_byte_end": end_byte,
            "canonical_line_start": self.line,
            "canonical_line_end": end_line,
            "text_sha256": _sha(data),
        })
        self.parts.append(text)
        self.char_pos, self.byte_pos = end_char, end_byte
        self.line += endings

    def result(self, extension):
        if not self.rows:
            raise _fail("no original-to-canonical coordinates resolved")
        path = "sources/" + _sha(self.asset.source_id.encode("utf-8")) + extension
        return CanonicalSource(
            source_id=self.asset.source_id, producer_path=path,
            text="".join(self.parts), temporal=self.asset.temporal,
            original_digests=(self.asset_digest,), renderer_id=self.renderer_id,
            origin_map=tuple(self.rows),
        )


def _identity(asset, *, validate_json=False):
    text = asset.raw.decode("utf-8")
    if validate_json:
        # JSON is retained verbatim, including escape sequences and whitespace.
        # Reject the non-JSON numeric constants accepted by Python by default.
        def bad_constant(value):
            raise ValueError(f"unsupported JSON constant: {value}")
        json.loads(text, parse_constant=bad_constant)
    result = _MappedText(asset, _DIRECT)
    for i, line in enumerate(_physical_lines(text), 1):
        result.append(line, {"kind": "byte_line", "line": i}, direct=True)
    if not result.rows:
        result.append("", {"kind": "byte_line", "line": 1}, direct=True)
    return result


def _csv(asset):
    """Keep exact CSV source, with field boundaries checked by csv.reader.

    A cell locator covers its literal field lexeme plus its trailing comma or
    record ending (if any). Quoted newlines remain part of that cell. A blank
    physical record gets its own row locator. No inferred header semantics.
    """
    text = asset.raw.decode("utf-8")
    expected = list(csv.reader(StringIO(text, newline=""), strict=True))
    result = _MappedText(asset, _CSV)
    pos, start, row, col = 0, 0, 1, 1
    quoted = False
    fields = []
    while pos < len(text):
        ch = text[pos]
        if ch == '"' and (quoted or pos == start):
            if quoted and pos + 1 < len(text) and text[pos+1] == '"':
                pos += 2
                continue
            quoted = not quoted
        elif not quoted and ch in ",\r\n":
            delimiter_len = 2 if text[pos:pos+2] == "\r\n" else 1
            end = pos + delimiter_len
            field = text[start:pos]
            if ch != "," and not fields and not field:
                result.append(text[start:end], {"kind": "csv_row", "row": row}, direct=True)
            else:
                actual = next(csv.reader([field], strict=True), []) if field else [""]
                if len(actual) != 1:
                    raise _fail("CSV field boundary is ambiguous")
                fields.extend(actual)
                result.append(text[start:end], {"kind": "csv_cell", "row": row, "column": col}, direct=True)
            start = pos = end
            if ch == ",":
                col += 1
            else:
                if row > len(expected) or fields != expected[row-1]:
                    raise _fail("CSV row does not match original parser")
                row += 1
                col = 1
                fields = []
            continue
        pos += 1
    if quoted:
        raise _fail("unclosed CSV quoted field")
    if start < len(text) or fields:
        field = text[start:]
        actual = next(csv.reader([field], strict=True), []) if field else [""]
        fields.extend(actual)
        if len(actual) != 1 or row > len(expected) or fields != expected[row-1]:
            raise _fail("CSV final row does not match original parser")
        result.append(field, {"kind": "csv_cell", "row": row, "column": col}, direct=True)
        row += 1
    if row - 1 != len(expected):
        raise _fail("CSV record coordinates do not match original parser")
    if not result.rows:
        result.append("", {"kind": "byte_line", "line": 1}, direct=True)
    return result


def _pdf(asset):
    _pin("pypdf", "7.3.1")
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(asset.raw), strict=True)
    if reader.is_encrypted:
        raise _fail("encrypted PDF is not supported")
    result = _MappedText(asset, _PDF)
    for page_no, page in enumerate(reader.pages, 1):
        text = page.extract_text()
        if not text or not text.strip():
            raise _fail(f"PDF page {page_no} has no accessible text (image-only or unresolved); no OCR")
        if "\ufffd" in text:
            raise _fail(f"PDF page {page_no} has unresolved character mapping")
        for line_no, line in enumerate(_physical_lines(text), 1):
            result.append(line.rstrip("\r\n") + "\n",
                          {"kind": "pdf_text_line", "page": page_no, "extracted_line": line_no})
    return result


def _docx(asset):
    _pin("python-docx", "1.2.0")
    _pin("lxml", "6.2.1")
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    doc = Document(BytesIO(asset.raw))
    result = _MappedText(asset, _DOCX)
    # These constructs can contribute text that python-docx's paragraph/table
    # accessors do not resolve faithfully. Do not silently omit them.
    unsupported = {qn("w:" + tag) for tag in (
        "drawing", "pict", "object", "instrText", "fldSimple", "sdt", "ins",
        "del", "moveFrom", "moveTo", "altChunk", "footnoteReference",
        "endnoteReference", "sym", "txbxContent",
    )}
    if any(node.tag in unsupported for node in doc.element.body.iter()):
        raise _fail("DOCX has unsupported embedded, field, or revision content")
    # Header/footer/footnote/comment parts are not projected into body text.
    for part in doc.part.package.parts:
        partname = str(part.partname)
        if re.match(r"/word/(?:header|footer|footnotes|endnotes|comments)\d*\.xml$", partname):
            from xml.etree import ElementTree
            root = ElementTree.fromstring(part.blob)
            if any(node.text for node in root.iter(qn("w:t"))) or any(node.tag in unsupported for node in root.iter()):
                raise _fail(f"DOCX has unresolved non-body text: {partname}")

    def paragraph(node, locator):
        text = Paragraph(node, doc).text
        # Cross-check visible text and native structural coordinate against
        # OOXML itself, including explicit tabs and line breaks.
        xml_text = "".join(
            (child.text or "") if child.tag == qn("w:t") else
            "\t" if child.tag == qn("w:tab") else
            "\n" if child.tag in {qn("w:br"), qn("w:cr")} else ""
            for child in node.iter()
        )
        if text != xml_text:
            raise _fail("DOCX paragraph text cannot resolve to original XML")
        result.append(text + "\n", locator)

    pnum = tnum = 0
    for node in doc.element.body:
        if node.tag == qn("w:p"):
            pnum += 1
            paragraph(node, {"kind": "docx_paragraph", "part": "word/document.xml", "paragraph": pnum})
        elif node.tag == qn("w:tbl"):
            tnum += 1
            for ri, row in enumerate(node.findall(qn("w:tr")), 1):
                for ci, cell in enumerate(row.findall(qn("w:tc")), 1):
                    if cell.find(qn("w:tbl")) is not None:
                        raise _fail("nested DOCX table coordinate is unsupported")
                    for pi, p in enumerate(cell.findall(qn("w:p")), 1):
                        paragraph(p, {"kind": "docx_table_cell", "part": "word/document.xml",
                                      "table": tnum, "row": ri, "cell": ci, "paragraph": pi})
        elif node.tag != qn("w:sectPr"):
            raise _fail("DOCX unsupported body element")
    if not any(part.strip() for part in result.parts):
        raise _fail("DOCX has no accessible body text")
    return result


def _value_text(value):
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    raise _fail("unresolved spreadsheet cell value")


def _xlsx(asset):
    _pin("openpyxl", "3.1.5")
    _pin("lxml", "6.2.1")
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(asset.raw), data_only=False, keep_links=False)
    cached = load_workbook(BytesIO(asset.raw), data_only=True, keep_links=False)
    result = _MappedText(asset, _XLSX)
    # Cell access is in actual stored coordinates, not an inferred matrix of
    # blank values. This pinned openpyxl interface avoids densely materializing
    # unused cells in sparse workbooks.
    if workbook.chartsheets:
        raise _fail("spreadsheet chart sheet is unsupported")
    for si, sheet in enumerate(workbook.worksheets, 1):
        if sheet._charts or sheet._images:
            raise _fail(f"spreadsheet sheet {sheet.title!r} has unresolved embedded chart/image")
        for _, cell in sorted(sheet._cells.items()):
            if cell.comment is not None:
                raise _fail(f"spreadsheet comment at {sheet.title}/{cell.coordinate} is unresolved")
            if cell.value is None:
                continue
            locator = {"kind": "xlsx_cell", "sheet": sheet.title, "sheet_index": si,
                       "cell": cell.coordinate, "number_format": cell.number_format}
            if cell.data_type == "f":
                if not isinstance(cell.value, str):
                    raise _fail(f"unsupported spreadsheet formula at {sheet.title}/{cell.coordinate}")
                value = cached[sheet.title][cell.coordinate].value
                result.append("Stored formula: " + cell.value + "\n",
                              {**locator, "value_kind": "stored_formula",
                               "cache_status": "absent" if value is None else "present"})
                if value is not None:
                    result.append("Cached result: " + _value_text(value) + "\n",
                                  {**locator, "value_kind": "cached_value"})
            else:
                # This is the stored value as decoded by openpyxl, not an
                # Excel-calculated or display-formatted value.
                result.append(_value_text(cell.value) + "\n",
                              {**locator, "value_kind": "stored_value", "data_type": cell.data_type})
    if not result.rows:
        raise _fail("spreadsheet has no accessible cell values")
    return result


def render_source(asset: SourceAsset) -> CanonicalSource:
    """Render or explicitly reject a source; never synthesize source content."""
    media = asset.media_type.split(";", 1)[0].strip().lower()
    try:
        if media == _PDF_MIME:
            return _pdf(asset).result(".txt")
        if media == _DOCX_MIME:
            return _docx(asset).result(".txt")
        if media == _XLSX_MIME:
            return _xlsx(asset).result(".txt")
        if media in ("text/csv", "application/csv"):
            return _csv(asset).result(".csv")
        if media.startswith("text/") or media in (
            "application/json", "application/xml", "application/javascript",
            "application/x-javascript", "application/yaml", "application/x-yaml",
            "application/toml", "application/sql", "application/x-sh",
        ) or media.endswith("+json") or media.endswith("+xml"):
            extension = PurePath(asset.name).suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,16}", extension):
                extension = ".txt"
            return _identity(asset, validate_json=media == "application/json" or media.endswith("+json")).result(extension)
        raise _fail(f"unsupported media type {media!r}")
    except AtlasError:
        raise
    except Exception as error:
        # Decoder errors are non-admission, not an empty or partial document.
        raise _fail(f"{asset.name}: {type(error).__name__}: {error}") from error


def verify_source_render(asset: SourceAsset, canonical: CanonicalSource) -> bool:
    """Re-resolve v1 text and original coordinates against exact original bytes.

    The producer path is intentionally assignable by the caller for a selected
    Git repository mirror; it is not part of the rendering itself.
    """
    expected = render_source(asset)
    if (canonical.source_id != expected.source_id or canonical.text != expected.text
            or canonical.temporal != expected.temporal
            or canonical.original_digests != expected.original_digests
            or canonical.renderer_id != expected.renderer_id
            or canonical.origin_map != expected.origin_map):
        raise _fail("canonical content, renderer or original coordinates failed readback")
    return True


def verify_retained_render(canonical: CanonicalSource, raw_assets) -> bool:
    """Validate a retained canonical source against actual persisted originals.

    Current capture deduplicates only exact raw SHA and compatible MIME/time,
    therefore every canonical source has one original digest; multiple routes
    may point to that same digest. Missing originals, unknown renderer/map
    versions, altered coordinate entries and altered canonical text all fail.
    """
    if len(canonical.original_digests) != 1 or not canonical.origin_map:
        raise _fail("retained render requires one exact original and a nonempty map")
    if canonical.renderer_id not in {_DIRECT, _CSV, _PDF, _DOCX, _XLSX}:
        raise _fail("unsupported retained renderer identity")
    try:
        digest = canonical.original_digests[0]
        raw = raw_assets[digest]
        if not isinstance(raw, bytes) or _sha(raw) != digest:
            raise _fail("retained original digest mismatch")
        first = canonical.origin_map[0]
        if type(first["map_version"]) is not int or first["map_version"] != MAP_VERSION:
            raise _fail("unsupported retained map version")
        asset = SourceAsset(canonical.source_id, first["original_name"],
                            first["original_media_type"], raw, canonical.temporal)
        return verify_source_render(asset, canonical)
    except AtlasError:
        raise
    except (KeyError, ValueError, TypeError) as error:
        raise _fail("invalid or unavailable retained original/map") from error
