from packages.applications.letters import CoverLetterRequest, CoverLetterResponse
from packages.llm import LLMClient, ModelUnavailable

from .instructions import INSTRUCTIONS
from .repository import LetterRepository


class InvalidApplicationContext(ValueError):
    pass


class LetterService:
    def __init__(self, repository: LetterRepository, client: LLMClient):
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
        result = await self.client.generate_json(
            INSTRUCTIONS,
            {
                **dict(row),
                "employerQuestions": request.employer_questions,
                "answers": answers,
            },
            CoverLetterResponse,
            timeout=24,
        )
        if any(question.question_id in answers for question in result.questions):
            raise ModelUnavailable("The model repeated an answered question")
        return result
