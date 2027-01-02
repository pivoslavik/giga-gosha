from os import environ

from pydantic import BaseModel, Field, PositiveInt, SecretStr

from packages.matching.config import MatchingConfig


class MLConfig(BaseModel):
    embedding_model: str = Field(min_length=1)
    embedding_revision: str = Field(min_length=1)
    llm_base_url: str
    llm_model: str
    llm_api_key: SecretStr

    def __init__(self) -> None:
        super().__init__(
            embedding_model=environ["ML_EMBEDDING_MODEL"].strip(),
            embedding_revision=environ["ML_EMBEDDING_REVISION"].strip(),
            llm_base_url=environ["ML_LLM_BASE_URL"].strip(),
            llm_model=environ["ML_LLM_MODEL"].strip(),
            llm_api_key=environ["ML_LLM_API_KEY"].strip(),
        )


class BrokerConfig(MatchingConfig):
    vacancies_topic: str
    vacancies_partitions: PositiveInt
    vacancies_replication_factor: PositiveInt
    vacancies_group: str
    vacancies_dlq_topic: str
