"""DSE AI Stock Bot API.

FastAPI app. CORS allows the frontend origin
https://trading.masconsultancy.org and http://localhost:8000.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import config, db
from .auth import get_current_user, public_user
from .db import Store, get_store
from .digest import router as digest_router
from .holdings import router as holdings_router
from .auth import router as auth_router
from .payments import router as payments_router

log = logging.getLogger(__name__)


class MePatch(BaseModel):
    whatsapp_number: str | None = None
    whatsapp_opt_in: bool | None = None




@asynccontextmanager
async def lifespan(app: FastAPI):
    store = get_store()
    store.init_schema()
    log.info("DSE AI Stock Bot API ready (db=%s)",
             "postgres" if store.is_postgres else "sqlite")
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="DSE AI Stock Bot API", version="1.0.0",
                  lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://trading.masconsultancy.org",
                       "http://localhost:8000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(holdings_router)
    app.include_router(digest_router)
    app.include_router(payments_router)

    @app.api_route("/health", methods=["GET", "HEAD"])
    def health(store: Store = Depends(get_store)):
        return {"status": "ok",
                "db": "postgres" if store.is_postgres else "sqlite"}

    @app.get("/api/config")
    def public_config():
        # bkash_number is null until BKASH_NUMBER is set and confirmed.
        # It is never hardcoded; see config.bkash_number().
        return {"bkash_number": config.bkash_number() or None}

    @app.get("/api/me")
    def me(user: dict = Depends(get_current_user),
           store: Store = Depends(get_store)):
        return public_user(store, user)

    @app.patch("/api/me")
    def update_me(body: MePatch,
                  user: dict = Depends(get_current_user),
                  store: Store = Depends(get_store)):
        updates: dict = {}
        if body.whatsapp_number is not None:
            updates["whatsapp_number"] = body.whatsapp_number
        if body.whatsapp_opt_in is not None:
            if store.is_postgres:
                updates["whatsapp_opt_in"] = bool(body.whatsapp_opt_in)
            else:
                updates["whatsapp_opt_in"] = 1 if body.whatsapp_opt_in else 0
        if updates:
            assignments = ", ".join(f"{k} = %({k})s" for k in updates)
            params = dict(updates)
            params["id"] = user["id"]
            store.execute(
                f"UPDATE users SET {assignments} WHERE id = %(id)s", params)
        updated = store.fetchone(
            "SELECT * FROM users WHERE id = %(id)s", {"id": user["id"]})
        return public_user(store, updated)

    return app


app = create_app()
