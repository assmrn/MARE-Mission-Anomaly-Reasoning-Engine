"""Mount legacy commands only by explicit operator opt-in at startup."""

import os
import secrets

from fastapi import Depends, Header, HTTPException


def mount(app, router):
    token = os.getenv("MARE_CONTROL_TOKEN", "").strip()
    if os.getenv("MARE_ENABLE_CONTROL") != "1" or not token:
        return

    def authorize(authorization: str | None = Header(default=None)):
        if not secrets.compare_digest(
            (authorization or "").encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(status_code=401, detail="Bearer token required")

    app.include_router(router, dependencies=[Depends(authorize)])
