from fastapi import FastAPI
from pydantic import BaseModel, HttpUrl

app = FastAPI(title="URL Preview Service")


class PreviewRequest(BaseModel):
    url: HttpUrl


class PreviewResponse(BaseModel):
    title: str | None = None
    description: str | None = None
    favicon: str | None = None


@app.get("/health", tags=["health"])
def health_check():
    return {"status": "ok"}


@app.post("/preview", response_model=PreviewResponse, tags=["preview"])
async def preview_url(payload: PreviewRequest):
    return PreviewResponse(title="test")
