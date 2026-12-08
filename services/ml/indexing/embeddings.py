import hashlib
from typing import List
from sentence_transformers import SentenceTransformer

_model: SentenceTransformer | None = None

def get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        # Загружаем легковесную и быструю модель
        _model = SentenceTransformer("all-MiniLM-L6-v2")
    return _model

def compute_embedding(text: str) -> List[float]:
    model = get_model()
    # normalize_embeddings=True делает векторы единичной длины (удобно для поиска)
    return model.encode(text, normalize_embeddings=True).tolist()

def compute_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()