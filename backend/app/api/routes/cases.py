from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select
from typing import List
from app.core.database import get_session
from app.models.database import Case

router = APIRouter(prefix="/cases", tags=["Cases"])

@router.post("/", response_model=Case)
def create_case(case: Case, session: Session = Depends(get_session)):
    session.add(case)
    session.commit()
    session.refresh(case)
    return case

@router.get("/", response_model=List[Case])
def list_cases(session: Session = Depends(get_session)):
    cases = session.exec(select(Case)).all()
    return cases