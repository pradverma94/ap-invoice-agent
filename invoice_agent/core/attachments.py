"""Step 4: where the originals of an invoice email's attachments are kept.

Every attachment is kept, whatever its type (PDF, image, CSV, a logo): nothing is skipped here, because the
extraction step is the one that reads each file and says what it is. An original is saved under the hash of
its content, so saving the same file again changes nothing.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .gmail import Attachment

FOLDER = "originals"


def save(data_dir: str | Path, a: Attachment) -> tuple[str, str]:
    """Write the original and return (sha256, path relative to the data folder)."""
    digest = hashlib.sha256(a.data).hexdigest()
    relative = f"{FOLDER}/{digest}{Path(a.filename).suffix.lower()}"
    path = Path(data_dir) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(a.data)
    return digest, relative
