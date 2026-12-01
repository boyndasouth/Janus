"""FastAPI app. Day 1 exposes only a liveness probe; scan routes arrive in Milestone 4."""

from fastapi import FastAPI

app = FastAPI(title="CurbCut API", version="0.1.0")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
