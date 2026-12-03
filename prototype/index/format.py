"""On-disk layout constants for the hybrid S3 index PoC."""

from __future__ import annotations

MAGIC = b"EIDX001\n"
INDEX_FIELDS = ("@timestamp", "service.name", "log_group", "level", "message")
TEXT_FIELDS = ("message",)
SEGMENT_FILES = ("meta.json", "columns.arrow.zst", "message.idx", "messages.bin.zst")
