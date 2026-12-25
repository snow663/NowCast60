"""Optional stateless, single-operator HTTP adapter. No access to private site histories."""

import os
import secrets
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .common import point
from .service import forecast

auth = HTTPBearer(auto_error=False)


class Coordinates(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    country: str | None = Field(default=None, pattern="^[a-zA-Z]{2}$")
    units: Literal["us", "metric", "auto"] = "auto"


def create_app():
    secret = os.environ.get("NOWCAST60_API_KEY", "")
    if len(secret) < 32 or not secret.isascii() or any(c.isspace() for c in secret):
        raise RuntimeError(
            "Set NOWCAST60_API_KEY to a private random token of at least 32 ASCII characters"
        )
    app = FastAPI(title="NowCast60", version=__version__, docs_url=None, redoc_url=None)

    @app.post("/v1/forecast", operation_id="forecast60")
    def forecast60(
        body: Coordinates,
        response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(auth)],
    ):
        if not credentials or not secrets.compare_digest(
            credentials.credentials.encode(), secret.encode()
        ):
            raise HTTPException(
                status_code=401, detail="Unauthorized", headers={"WWW-Authenticate": "Bearer"}
            )
        response.headers["Cache-Control"] = "no-store"
        # Coordinates only. No geocoder, user file paths, URLs or profile lookup.
        loc = point(body.latitude, body.longitude)
        return forecast(location=f"{loc['lat']},{loc['lon']}", country=body.country, units=body.units)

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8765, access_log=False)
