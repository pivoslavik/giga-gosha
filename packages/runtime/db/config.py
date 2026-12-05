from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="POSTGRES_")

    host: str
    port: int
    db: str
    user: str
    password: str = Field(repr=False)
    min_size: int = Field(default=1, ge=0)
    max_size: int = Field(default=5, ge=1)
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
