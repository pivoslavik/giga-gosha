from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.matching.config import MatchingConfig


class MLConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ML_")
    embedding_model: str = "intfloat/multilingual-e5-small"
    embedding_revision: str = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")


class BrokerConfig(MatchingConfig):
    vacancies_topic: str
    vacancies_partitions: PositiveInt = 1
    vacancies_replication_factor: PositiveInt = 1
    vacancies_group: str = "ml.indexing.v1"
    vacancies_dlq_topic: str = "vacancies.invalid.v1"
