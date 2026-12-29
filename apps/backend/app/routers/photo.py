"""Profile photo endpoints.

One photo for the whole app (Resume Matcher is single-user). The frontend crops
and scales it to the 1-inch ID format (25 x 35 mm) before upload; templates show
it in the top-right corner when the "show photo" template option is on.
The file lives in the data directory, which is gitignored personal data.
"""

import logging
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import Response

from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/photo", tags=["Photo"])

PHOTO_FILENAME = "profile_photo"
MAX_PHOTO_BYTES = 2 * 1024 * 1024

# Magic bytes of the accepted formats; the declared content type is not trusted.
_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
)


def _photo_path() -> Path:
    """Path of the stored photo (read at call time so tests can move data_dir)."""
    return Path(settings.data_dir) / PHOTO_FILENAME


def _detect_media_type(data: bytes) -> str | None:
    """Return the image media type from the file's magic bytes, or None."""
    for signature, media_type in _SIGNATURES:
        if data.startswith(signature):
            return media_type
    return None


@router.get("")
async def get_photo() -> Response:
    """Return the stored profile photo, or 404 when none was uploaded."""
    path = _photo_path()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="No photo uploaded")
    except OSError:
        logger.exception("Failed to read profile photo")
        raise HTTPException(status_code=500, detail="Could not read photo")
    media_type = _detect_media_type(data)
    if media_type is None:
        logger.warning("Stored profile photo has an unknown format")
        raise HTTPException(status_code=404, detail="No photo uploaded")
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "no-store"},
    )


@router.put("")
async def upload_photo(file: UploadFile) -> dict[str, str]:
    """Store a JPEG or PNG profile photo of at most 2 MB, replacing any old one."""
    data = await file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo is larger than 2 MB")
    if _detect_media_type(data) is None:
        raise HTTPException(status_code=400, detail="Photo must be a JPEG or PNG image")

    path = _photo_path()
    tmp_path = path.with_name(f"{PHOTO_FILENAME}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_bytes(data)
        os.replace(tmp_path, path)
    except OSError:
        logger.exception("Failed to store profile photo")
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save photo")
    return {"message": "Photo saved"}


@router.delete("")
async def delete_photo() -> dict[str, str]:
    """Delete the stored profile photo. Deleting when none exists succeeds."""
    try:
        _photo_path().unlink(missing_ok=True)
    except OSError:
        logger.exception("Failed to delete profile photo")
        raise HTTPException(status_code=500, detail="Could not delete photo")
    return {"message": "Photo deleted"}
