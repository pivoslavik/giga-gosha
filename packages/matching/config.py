from pydantic import PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.kafka import ensure_topics


class MatchingConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KAFKA_")
    brokers: str
    matching_topic: str
    matching_results_topic: str = "matching.results.v1"
    matching_dlq_topic: str = "matching.invalid.v1"
    matching_partitions: PositiveInt = 1
    matching_replication_factor: PositiveInt = 1
    matching_jobs_group: str = "ml.matching.v1"
    matching_results_group: str = "bot.matching.v1"

    async def ensure_topics(self):
        await ensure_topics(
            self.brokers,
            [self.matching_topic, self.matching_results_topic, self.matching_dlq_topic],
            self.matching_partitions,
            self.matching_replication_factor,
        )
