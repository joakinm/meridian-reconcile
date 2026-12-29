from __future__ import annotations

import email
import hashlib
from email import policy
from pathlib import Path

import openpyxl
from pypdf import PdfReader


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
    body_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                body_parts.append(part.get_content())
    else:
        body_parts.append(msg.get_content())
    return "\n".join(headers) + "\n\n" + "\n".join(p.strip() for p in body_parts if p).strip()
