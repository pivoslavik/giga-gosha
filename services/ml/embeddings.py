import asyncio
from collections.abc import Sequence
from math import hypot


class Embeddings:
    def __init__(self, model, name: str):
        self.model = model
        self.name = name
        self._lock = asyncio.Lock()

    @classmethod
    def load(cls, name: str, revision: str):
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(name, revision=revision, device="cpu")
        return cls(model, f"{name}@{revision}")

    def _encode(self, prefix: str, text: str) -> list[float]:
        tokenizer = self.model.tokenizer
        tokens = tokenizer.encode(text, add_special_tokens=False, truncation=False)
        size = self.model.max_seq_length - 8
        chunks = [
            prefix + tokenizer.decode(tokens[i : i + size])
            for i in range(0, len(tokens), size)
        ]
        if not chunks:
            raise ValueError("Empty embedding input")
        vectors = self.model.encode(
            chunks, normalize_embeddings=True, batch_size=8, show_progress_bar=False
        )
        # A partial final chunk must not outweigh an entire page of experience.
        total = sum(
            vector * min(size, len(tokens) - i * size)
            for i, vector in enumerate(vectors)
        )
        return (total / hypot(*total)).tolist()

    async def encode(self, text: str, *, resume: bool = False) -> list[float]:
        async with self._lock:
            return await asyncio.to_thread(
                self._encode, "query: " if resume else "passage: ", text
            )


def similarity(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))
