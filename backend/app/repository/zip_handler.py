"""Validate and read untrusted ZIP archives without writing to the filesystem."""

import hashlib
import re
import stat
import struct
from dataclasses import dataclass
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from app.config import settings
from app.repository.file_filter import source_language


class ArchiveError(ValueError):
    """Safe, user-facing archive error."""


@dataclass(frozen=True)
class Source:
    path: str
    language: str
    content: str
    digest: str


def _preflight(data: bytes):
    if len(data) > settings.max_upload_mb * 1024**2:
        raise ArchiveError("Archive exceeds the upload limit.")
    if not data.startswith(b"PK\x03\x04"):
        raise ArchiveError("Please select a non-empty ZIP archive.")
    # Bound metadata allocation before ZipFile creates a ZipInfo for each record.
    if data.count(b"PK\x01\x02") > settings.max_files * 5:
        raise ArchiveError("Too many archive entries.")


def _entries(archive: ZipFile, strip_root: bool):
    expanded = 0
    seen = set()
    root = None
    for info in archive.infolist():
        # Some Windows ZIP writers use backslashes. Canonicalize before checking
        # traversal and duplicates, so mixed separators cannot bypass either.
        raw = info.orig_filename.replace("\\", "/")
        parts = raw.removesuffix("/").split("/")
        if (
            len(raw.encode()) > 1024
            or len(parts) > 64
            or re.search(r"[:\\\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", raw)
            or any(part in ("", ".", "..") for part in parts)
        ):
            raise ArchiveError("Unsafe file path in archive.")
        if stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFDIR, stat.S_IFREG):
            raise ArchiveError("Links and special files are not supported.")
        if info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise ArchiveError("Only unencrypted stored or deflated ZIP files are supported.")
        if raw.endswith("/"):
            continue
        expanded += info.file_size
        if expanded > settings.max_expanded_mb * 1024**2:
            raise ArchiveError("Uncompressed archive exceeds the size limit.")
        if strip_root:
            root = root or parts[0]
            if len(parts) < 2 or parts[0] != root:
                raise ArchiveError("Invalid repository archive root.")
            parts = parts[1:]
        path = "/".join(parts)
        if path in seen:
            raise ArchiveError("Duplicate file path in archive.")
        seen.add(path)
        if len(seen) > settings.max_files * 5:
            raise ArchiveError("Too many archive entries.")
        yield info, path


def _read(data: bytes, strip_root=False, exclusions=(), validate_only=False):
    _preflight(data)
    files = {}
    skipped = 0
    try:
        with ZipFile(BytesIO(data)) as archive:
            for info, path in _entries(archive, strip_root):
                if validate_only:
                    continue
                lang = source_language(path, exclusions)
                if not lang or not 0 < info.file_size <= settings.max_file_bytes:
                    skipped += 1
                    continue
                with archive.open(info) as stream:
                    raw = stream.read(settings.max_file_bytes + 1)
                if len(raw) != info.file_size:
                    raise ArchiveError("Incorrect file size in archive.")
                try:
                    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
                except UnicodeDecodeError:
                    skipped += 1
                    continue
                if (
                    "\x00" in text
                    or not text.strip()
                    or re.search(
                        r"(?im)^(?://|#|/\*|\*|<!--)\s*(?:code generated|auto-generated)",
                        text[:512],
                    )
                ):
                    skipped += 1
                    continue
                if len(files) >= settings.max_files:
                    raise ArchiveError("Too many eligible source files.")
                files[path] = Source(path, lang, text, hashlib.sha256(raw).hexdigest())
    except ArchiveError:
        raise
    except (
        BadZipFile,
        ValueError,
        EOFError,
        CompressionError,
        OSError,
        RuntimeError,
        struct.error,
    ):
        raise ArchiveError("Invalid or unsupported ZIP archive.") from None
    if not validate_only and not files:
        raise ArchiveError("No supported text files remained after filtering.")
    return files, skipped


def validate_archive(data: bytes) -> None:
    """Check metadata before queuing. Content and CRC checks run in the worker."""
    _read(data, validate_only=True)


def read_sources(data: bytes, exclusions: list[str], *, github: bool = False):
    patterns = (*settings.exclude_patterns, *exclusions)
    return _read(data, github, patterns)
