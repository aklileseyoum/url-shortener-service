import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, HttpUrl

from .parser import parse_metadata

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
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
        try:
            response = await client.get(str(payload.url))
            response.raise_for_status()
        except httpx.TimeoutException as e:
            raise HTTPException(status_code=504, detail="Request timed out") from e
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=str(e))

        data = parse_metadata(response.text, str(response.url))

    return PreviewResponse(**data)
