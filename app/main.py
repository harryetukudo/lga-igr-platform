"""IGR platform: a modular monolith. Each module in app/modules owns its routes and logic;
they share one PostgreSQL database and one transaction per request."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg import errors as pgerr

from .modules import (admin, approvals, billing, enforcement, field, ledger, notify, payers, payments,  # noqa: F401
                      receipts, reconciliation, reports, revenue, selfservice)

app = FastAPI(title="LGA IGR Platform", version="0.1.0",
              description="Payer registry, billing, digital collections, reconciliation, enforcement and reporting "
                          "for a local government revenue authority.")

for m in (admin, payers, revenue, billing, payments, receipts, approvals, reconciliation, enforcement, field,
          selfservice, reports, notify):
    app.include_router(m.router)
app.include_router(enforcement.obj_router)


@app.exception_handler(pgerr.RaiseException)
async def db_rule(request: Request, exc: pgerr.RaiseException):
    # A database-enforced control fired (append-only table, bad reversal, over-allocation...).
    return JSONResponse({"detail": {"code": "integrity_rule", "message": exc.diag.message_primary}}, status_code=409)


@app.exception_handler(pgerr.CheckViolation)
async def db_check(request: Request, exc: pgerr.CheckViolation):
    return JSONResponse({"detail": {"code": "check_violation", "message": exc.diag.message_primary,
                                    "constraint": exc.diag.constraint_name}}, status_code=409)


@app.exception_handler(pgerr.ExclusionViolation)
async def db_excl(request: Request, exc: pgerr.ExclusionViolation):
    return JSONResponse({"detail": {"code": "overlap", "message": "Overlapping date range"}}, status_code=409)


@app.exception_handler(RequestValidationError)
async def validation(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": {"code": "validation", "message": "Invalid input", "errors": exc.errors()}},
                        status_code=422)


@app.get("/healthz", include_in_schema=False)
def health():
    from .db import transaction
    with transaction() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


WEB = Path(__file__).parent / "web"
app.mount("/portal", StaticFiles(directory=WEB, html=True), name="portal")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/portal/")
