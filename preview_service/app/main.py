from urllib.parse import urljoin

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, HttpUrl

from .parser import parse_metadata
from .security import UnsafeURLError, validate_url

app = FastAPI(title="URL Preview Service")

MAX_REDIRECTS = 3
MAX_BYTES = 1_000_000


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
    url = str(payload.url)
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
        try:
            for _ in range(MAX_REDIRECTS + 1):
                await validate_url(url)
                response = await client.get(url)
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                break
            else:
                raise HTTPException(status_code=502, detail="Too many redirects")

            response.raise_for_status()
        except UnsafeURLError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except httpx.TimeoutException as e:
            raise HTTPException(status_code=504, detail="Request timed out") from e
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=str(e))

    if "text/html" not in response.headers.get("content-type", ""):
        return PreviewResponse()

    data = parse_metadata(response.text, str(response.url))

    return PreviewResponse(**data)
