from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="ACPIA - Agentic Child Protection Investigation Assistant")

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