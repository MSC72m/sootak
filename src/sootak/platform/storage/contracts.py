"""Storage-layer DTOs shared by platform storage and its callers."""

from dataclasses import dataclass


@dataclass(slots=True)
class UploadPartETag:
    part_number: int
    etag: str
