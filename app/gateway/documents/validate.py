"""Validation des fichiers recus (V05), AVANT toute analyse.

Les signatures binaires et le decodage UTF-8 priment sur l'extension.
Seuls les fichiers texte valides peuvent etre interpretes comme CSV.
L'en-tete Content-Type fourni par le client est ignore.
"""
from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

MAX_BYTES = 10 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED = 50 * 1024 * 1024
MAX_ZIP_RATIO = 100
MAX_ZIP_ENTRIES = 2_000

PDF = "application/pdf"
PNG = "image/png"
JPEG = "image/jpeg"
TIFF = "image/tiff"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TEXT = "text/plain"
CSV = "text/csv"
SUPPORTED = {PDF, PNG, JPEG, TIFF, DOCX, XLSX, TEXT, CSV}


class Rejected(Exception):
    """Fichier refuse ; ``code`` est stable et renvoye au client."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Checked:
    mime_type: str
    filename: str
    size: int


def safe_filename(name: str | None) -> str:
    name = unicodedata.normalize("NFKC", name or "document")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^\w.\- ]", "_", name).strip(" .")
    return (name or "document")[:200]


def _office_kind(data: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Rejected("corrupt_archive") from None
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise Rejected("archive_too_many_entries")
    total = sum(i.file_size for i in infos)
    packed = max(1, sum(i.compress_size for i in infos))
    if total > MAX_ZIP_UNCOMPRESSED or total / packed > MAX_ZIP_RATIO:
        raise Rejected("archive_bomb_suspected")
    if any(i.filename.startswith("/") or ".." in i.filename.split("/") for i in infos):
        raise Rejected("archive_path_traversal")
    names = {i.filename for i in infos}
    if "[Content_Types].xml" not in names:
        raise Rejected("unsupported_type")
    if any(n.startswith("word/") for n in names):
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise Rejected("macro_document")
        return DOCX
    if any(n.startswith("xl/") for n in names):
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise Rejected("macro_document")
        return XLSX
    raise Rejected("unsupported_type")


def sniff(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return TIFF
    if data.startswith(b"PK\x03\x04"):
        return _office_kind(data)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Rejected("unsupported_type") from None
    if "\x00" in text:
        raise Rejected("unsupported_type")
    return TEXT


def check(data: bytes, filename: str | None, max_bytes: int = MAX_BYTES) -> Checked:
    if not data:
        raise Rejected("empty_file")
    if len(data) > max_bytes:
        raise Rejected("file_too_large")
    mime_type = sniff(data)
    name = safe_filename(filename)
    if mime_type == TEXT and name.casefold().endswith(".csv"):
        mime_type = CSV
    return Checked(mime_type=mime_type, filename=name, size=len(data))
