from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from app.core.database import create_db_and_tables
from app.api.routes import cases, upload

app = FastAPI(title="ACPIA - Agentic Child Protection Investigation Assistant")

@app.on_event("startup")
def on_startup():
    create_db_and_tables()

app.include_router(cases.router, prefix="/api/v1")
app.include_router(upload.router, prefix="/api/v1")
 
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
def root():
    return {"status": "ACPIA backend running", "version": "0.1.0"}

@app.post("/upload/")
async def upload_evidence(files: list[UploadFile] = File(...)):
    # Temporary placeholder
    return {"message": f"Received {len(files)} files", "filenames": [f.filename for f in files]}