"""File-type detection and category/extension registry.

A single source of truth mapping every supported file kind to its engine
category, so the GUI picker, the CLI, and the watcher all agree on what is
processable and which engine handles it.
"""
from __future__ import annotations

from pathlib import Path

IMAGE_EXTS = {".png", ".apng", ".jpg", ".jpeg", ".jfif", ".webp", ".tif", ".tiff",
              ".bmp", ".gif", ".heic", ".heif", ".avif"}

AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".m4a"}

VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".3gp"}

OOXML_EXTS = {".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm"}
ODF_EXTS = {".odt", ".ods", ".odp"}
HTML_EXTS = {".html", ".htm", ".xhtml"}

DOCUMENT_EXTS = OOXML_EXTS | ODF_EXTS | HTML_EXTS | {".pdf", ".epub", ".rtf", ".svg"}

ALL_EXTS = IMAGE_EXTS | AUDIO_EXTS | VIDEO_EXTS | DOCUMENT_EXTS


def category_for(path: str | Path) -> str:
    """Return 'image', 'audio', 'video', 'document', or 'other' for a path."""
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in AUDIO_EXTS:
        return "audio"
    if suffix in VIDEO_EXTS:
        return "video"
    if suffix in DOCUMENT_EXTS:
        return "document"
    return "other"


def is_supported(path: str | Path) -> bool:
    return category_for(path) != "other"


def iter_supported(paths):
    """Filter an iterable of paths to only the supported ones."""
    for p in paths:
        if is_supported(p):
            yield p
