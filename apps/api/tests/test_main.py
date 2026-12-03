import httpx

from janus.main import app


async def test_healthz_without_dependencies() -> None:
    """The module-level app starts with nothing configured (tests strip the .env)."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "not_configured", "redis": "not_configured"}
