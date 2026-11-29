from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.database import create_db_and_tables
from app.core.config import settings
from app.api.routes import cases, upload


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


app = FastAPI(
    title="ACPIA - Agentic Child Protection Investigation Assistant",
    lifespan=lifespan,
)

app.include_router(cases.router, prefix="/api/v1")
app.include_router(upload.router, prefix="/api/v1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
def root():
    return {"status": "ACPIA backend running", "version": "0.1.0"}