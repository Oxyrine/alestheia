"""The deployed service: uvicorn dlra.serve:create_app --factory

Serves dlra.web.app: the supplier dashboard, the buyer page, the Razorpay webhook, the JSON API and /about.
The database is rebuilt from data/demo/ on every boot (all data is synthetic). See dlra/web/app.py for DLRA_MODE.
"""
from fastapi import FastAPI

from dlra.web import app as web


def create_app(db_path: str | None = None) -> FastAPI:
    return web.create_app(db_path)
