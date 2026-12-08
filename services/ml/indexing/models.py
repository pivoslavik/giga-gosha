from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel

class VacancyUpsertedEvent(BaseModel):
    vacancy_id: str
    revision: int
    source: str
    title: str
    responsibilities: str
    published_at: datetime
    city: Optional[str] = None
    work_format: Optional[str] = None
    schedule: Optional[str] = None

class VacancyIndexRecord(BaseModel):
    vacancy_id: str
    vacancy_revision: int
    source: str
    title: str
    published_at: datetime
    city: Optional[str]
    work_format: Optional[str]
    schedule: Optional[str]
    specializations: List[str]
    responsibilities_hash: str
    embedding: List[float]
    embedding_model: str
    index_cursor: int
    indexed_at: datetime