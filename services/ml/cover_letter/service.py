from packages.applications.letters import CoverLetterRequest, CoverLetterResponse
from .client import LetterClient
from .repository import LetterRepository


class InvalidApplicationContext(ValueError):
    pass


class LetterService:
    def __init__(self, repository: LetterRepository, client: LetterClient):
        self.repository = repository
        self.client = client

    async def generate(self, request: CoverLetterRequest) -> CoverLetterResponse:
        row = await self.repository.context(request)
        if row is None:
            raise InvalidApplicationContext
        answers = {
            key: value
            for key, value in request.answers.items()
            if value is not None and str(value).strip()
        }
        return await self.client.generate(
            {
                **dict(row),
                "employerQuestions": request.employer_questions,
                "answers": answers,
            }
        )
