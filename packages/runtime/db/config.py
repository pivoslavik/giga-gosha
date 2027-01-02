from pydantic import AliasChoices, Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="POSTGRES_")

    host: str
    port: int
    db: str
    user: str
    password: str = Field(repr=False)
    min_size: int = Field(
        default=1,
        validation_alias=AliasChoices(
            "POSTGRES_POOL_MIN_SIZE", "POSTGRES_MIN_SIZE", "min_size"
        ),
        ge=0,
    )
    max_size: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "POSTGRES_POOL_MAX_SIZE", "POSTGRES_MAX_SIZE", "max_size"
        ),
        ge=1,
    )
    command_timeout: float = Field(default=30.0, gt=0)

    @property
    def dsn(self) -> str:
        return str(
            PostgresDsn.build(
                scheme="postgresql",
                username=self.user,
                password=self.password,
                host=self.host,
                port=self.port,
                path=self.db,
            )
        )
