from fastapi import FastAPI

app = FastAPI(
    title="ZENTRIX Discord API",
    version="0.1.0",
    description="API and administration backend for the ZENTRIX Discord team application bot.",
)


@app.get("/", tags=["status"])
async def home() -> dict[str, str]:
    return {"service": "ZENTRIX Discord API", "status": "online"}


@app.get("/health", tags=["status"])
async def health() -> dict[str, str]:
    return {"status": "ok"}
