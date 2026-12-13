"""Public offer and simulation only. Never mount the repository or Sellbird's app."""

import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pilote_sav import demandes
from pilote_sav.dossiers import Delays, simulation

ROOT = Path(__file__).parent
FONTS = ROOT.parent / "sellbird" / "web" / "fonts"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.state.inbox = demandes.DB


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method == "POST":
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({}, status_code=415)
        size = request.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 4 or int(size) > 4096:
            return JSONResponse({}, status_code=413)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Do not reflect contact details in validation errors.
    return JSONResponse({"detail": "Merci de vérifier les champs."}, status_code=422)


@app.get("/")
def home():
    return FileResponse(ROOT / "index.html")


@app.get("/api/demo")
def demo(delays: Annotated[Delays, Query()]):
    # No access to Shopify or to a sales workspace, even on a configured machine.
    return simulation(delays)


@app.post("/api/demandes", status_code=201)
def request_demo(form: demandes.RequestDemo, request: Request):
    try:
        accepted = demandes.save(request.app.state.inbox, form)
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Enregistrement indisponible.") from None
    if not accepted:
        raise HTTPException(429, "Trop de demandes. Réessayez plus tard.")
    return {"ok": True}


app.mount("/fonts", StaticFiles(directory=FONTS))
app.mount("/static", StaticFiles(directory=ROOT / "static"))
