"""服务入口：同时提供 /api 与前端静态资源。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api import router
from .seed import ensure_data

STATIC_DIR = Path(__file__).resolve().parent / "webroot"


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_data()
    yield


app = FastAPI(title="AfterSales Agent API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)

if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
