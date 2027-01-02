from os import environ

from pydantic import BaseModel, ConfigDict, PositiveInt

from packages.runtime.kafka import ensure_topics


class MatchingConfig(BaseModel):
    model_config = ConfigDict(str_min_length=1, str_strip_whitespace=True)

    brokers: str
    matching_topic: str
    matching_results_topic: str
    matching_dlq_topic: str
    matching_partitions: PositiveInt
    matching_replication_factor: PositiveInt
    matching_jobs_group: str
    matching_results_group: str

    def __init__(self) -> None:
        super().__init__(
            **{
                name: environ[f"KAFKA_{name.upper()}"]
                for name in type(self).model_fields
            }
        )

    async def ensure_topics(self):
        await ensure_topics(
            self.brokers,
            [self.matching_topic, self.matching_results_topic, self.matching_dlq_topic],
            self.matching_partitions,
            self.matching_replication_factor,
        )
