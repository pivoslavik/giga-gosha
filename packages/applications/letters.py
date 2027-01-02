from typing import Any
from uuid import UUID

from pydantic import Field, model_validator

from .models import Model, UserQuestion


class CoverLetterResponse(Model):
    cover_letter: str | None = Field(alias="coverLetter", min_length=1)
    questions: list[UserQuestion] = Field(alias="questionsForUser")

    @model_validator(mode="after")
    def validate_content(self):
        if self.cover_letter is not None and not self.cover_letter.strip():
            raise ValueError("Cover letter must not be blank")
        if (self.cover_letter is None) != bool(self.questions):
            raise ValueError("Expected either a cover letter or questions")
        if len({q.question_id for q in self.questions}) != len(self.questions):
            raise ValueError("Question IDs must be unique")
        return self


class CoverLetterRequest(Model):
    application_id: UUID = Field(alias="applicationId")
    user_id: str = Field(alias="userId", min_length=1)
    vacancy_id: str = Field(alias="vacancyId", min_length=1)
    vacancy_revision: int = Field(alias="vacancyRevision", gt=0)
    resume_id: str = Field(alias="resumeId", min_length=1)
    employer_questions: list[dict[str, Any]] = Field(alias="employerQuestions")
    answers: dict[str, Any]
