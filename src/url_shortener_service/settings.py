from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    environment: str = "development"
    model_config = SettingsConfigDict(env_file=".env")

    postgres_host_local: str = "localhost"
    postgres_host: str = "postgres"
    postgres_port: str = "5433"
    postgres_user: str
    postgres_password: str
    postgres_db: str
    secret_key: str
    redis_url: str = "redis://localhost:6379/0"
    preview_service_url: str = "http://localhost:8001"
    cors_origins: list[str] = ["http://localhost:5173"]


settings = Settings()  # type: ignore[call-arg]
