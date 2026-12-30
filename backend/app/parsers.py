from __future__ import annotations

import email
import hashlib
import re
from email import policy
from html.parser import HTMLParser
from pathlib import Path

import openpyxl
from pypdf import PdfReader


class _HtmlTextExtractor(HTMLParser):
    _IGNORE_TAGS = {"script", "style", "head", "noscript"}
    _BLOCK_TAGS = {
        "p",
        "br",
        "div",
        "tr",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "section",
        "article",
        "header",
        "footer",
    }
    _CELL_TAGS = {"td", "th"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._IGNORE_TAGS:
            self._ignore_depth += 1
        elif self._ignore_depth == 0:
            if t in self._BLOCK_TAGS:
                self._chunks.append("\n")
            elif t in self._CELL_TAGS:
                self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._IGNORE_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
        elif self._ignore_depth == 0:
            if t in self._BLOCK_TAGS:
                self._chunks.append("\n")
            elif t in self._CELL_TAGS:
                self._chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln).strip()


def _html_to_text(html_content: str) -> str:
    parser = _HtmlTextExtractor()
    parser.feed(html_content)
    parser.close()
    return parser.get_text()


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_document_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".xlsx":
        return _read_xlsx(path)
    if suffix == ".eml":
        return _read_eml(path)
    if suffix == ".txt":
        return path.read_text(encoding="utf-8", errors="replace").strip()
    raise ValueError(f"Unsupported file format: {suffix}")


def _read_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"[Page {idx}]\n{text}")
    return "\n\n".join(pages).strip()


def _read_xlsx(path: Path) -> str:
    wb = openpyxl.load_workbook(str(path), data_only=True)
    try:
        sections: list[str] = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows: list[str] = []
            for row in ws.iter_rows(values_only=True):
                cleaned = [str(cell).strip() if cell is not None else "" for cell in row]
                if any(cleaned):
                    rows.append(" | ".join(cleaned))
            if rows:
                sections.append(f"[Sheet: {sheet_name}]\n" + "\n".join(rows))
        return "\n\n".join(sections).strip()
    finally:
        wb.close()


def _read_eml(path: Path) -> str:
    raw_bytes = path.read_bytes()
    msg = email.message_from_bytes(raw_bytes, policy=policy.default)
    headers = [
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
        f"Date: {msg.get('Date', '')}",
        f"Message-ID: {msg.get('Message-ID', '')}",
        f"Subject: {msg.get('Subject', '')}",
    ]
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            if "attachment" in str(part.get("Content-Disposition", "")).lower():
                continue
            ctype = part.get_content_type()
            content = part.get_content()
            if isinstance(content, bytes):
                continue
            if isinstance(content, str) and content.strip():
                if ctype == "text/plain":
                    plain_parts.append(content.strip())
                elif ctype == "text/html":
                    extracted = _html_to_text(content)
                    if extracted:
                        html_parts.append(extracted)
    else:
        ctype = msg.get_content_type()
        content = msg.get_content()
        if not isinstance(content, bytes) and isinstance(content, str) and content.strip():
            if ctype == "text/html":
                extracted = _html_to_text(content)
                if extracted:
                    html_parts.append(extracted)
            else:
                plain_parts.append(content.strip())

    body_parts = plain_parts if plain_parts else html_parts
    body_text = "\n".join(p.strip() for p in body_parts if p).strip()
    if body_text:
        return "\n".join(headers) + "\n\n" + body_text
    return "\n".join(headers)
