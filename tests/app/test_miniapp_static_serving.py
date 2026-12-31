"""Tests for MiniApp static serving from the API (SPA fallback + traversal guard)."""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

import sootak.app.api.main as main_module
from sootak.app.api.main import app


pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch: pytest.MonkeyPatch):
    static_dir = tmp_path / "static"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>miniapp-spa</body></html>")
    (static_dir / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(main_module, "_STATIC_DIR", static_dir)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.mark.asyncio
async def test_miniapp_root_and_spa_fallback(client: AsyncClient) -> None:
    root = await client.get("/miniapp")
    assert root.status_code == 200
    assert "miniapp-spa" in root.text
    deep = await client.get("/miniapp/transcript/abc123")
    assert deep.status_code == 200
    assert "miniapp-spa" in deep.text


@pytest.mark.asyncio
async def test_miniapp_asset_served(client: AsyncClient) -> None:
    resp = await client.get("/miniapp/assets/app.js")
    assert resp.status_code == 200
    assert "console.log(1)" in resp.text


@pytest.mark.asyncio
async def test_miniapp_path_traversal_rejected(client: AsyncClient) -> None:
    resp = await client.get("/miniapp/%2e%2e/%2e%2e/pyproject.toml")
    # Falls back to the SPA index; never the traversed file's contents.
    assert "miniapp-spa" in resp.text
    assert "dependencies" not in resp.text


@pytest.mark.asyncio
async def test_miniapp_not_built_returns_404(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "_STATIC_DIR", tmp_path)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/miniapp")
    assert resp.status_code == 404
