"""Integration tests for the profile photo endpoints (/api/v1/photo)."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.photo import MAX_PHOTO_BYTES
from app.schemas.models import PageFitSettings, TemplateSettings
from app.services.page_fit import page_fit_from_template_settings

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_photo_missing_returns_404(client: AsyncClient) -> None:
    async with client:
        resp = await client.get("/api/v1/photo")
    assert resp.status_code == 404


async def test_upload_get_replace_delete(client: AsyncClient) -> None:
    async with client:
        put = await client.put(
            "/api/v1/photo", files={"file": ("p.jpg", JPEG, "image/jpeg")}
        )
        assert put.status_code == 200
        got = await client.get("/api/v1/photo")
        assert got.status_code == 200
        assert got.headers["content-type"] == "image/jpeg"
        assert got.content == JPEG

        # The media type comes from the bytes, not the declared type.
        await client.put("/api/v1/photo", files={"file": ("p.jpg", PNG, "image/jpeg")})
        got = await client.get("/api/v1/photo")
        assert got.headers["content-type"] == "image/png"
        assert got.content == PNG

        assert (await client.delete("/api/v1/photo")).status_code == 200
        assert (await client.get("/api/v1/photo")).status_code == 404
        # Deleting again is not an error.
        assert (await client.delete("/api/v1/photo")).status_code == 200


async def test_rejects_non_image(client: AsyncClient) -> None:
    async with client:
        resp = await client.put(
            "/api/v1/photo", files={"file": ("x.jpg", b"<svg/>", "image/jpeg")}
        )
        assert resp.status_code == 400
        assert (await client.get("/api/v1/photo")).status_code == 404


async def test_rejects_oversized(client: AsyncClient) -> None:
    big = JPEG + b"\x00" * MAX_PHOTO_BYTES
    async with client:
        resp = await client.put(
            "/api/v1/photo", files={"file": ("big.jpg", big, "image/jpeg")}
        )
        assert resp.status_code == 413


def test_show_photo_reaches_print_query() -> None:
    saved = TemplateSettings(showPhoto=True)
    fit = page_fit_from_template_settings(saved)
    assert fit.showPhoto is True
    assert fit.to_query()["showPhoto"] == "true"
    assert PageFitSettings().to_query()["showPhoto"] == "false"
