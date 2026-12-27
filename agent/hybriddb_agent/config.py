import os
from dataclasses import dataclass


def _get(name: str, default: str) -> str:
    # Compose passes unset variables as empty strings, so empty means "use the default".
    return os.environ.get(name) or default


@dataclass(frozen=True)
class Config:
    database: str
    interval_s: int
    model_interval_s: int
    unused_index_days: int
    advice_days: int
    api_key: str
    base_url: str
    model: str

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            database=_get("HYBRIDDB_DATABASE", _get("POSTGRES_DB", "hybriddb")),
            interval_s=int(_get("HYBRIDDB_INTERVAL_S", "300")),
            model_interval_s=int(_get("HYBRIDDB_LLM_INTERVAL_S", "3600")),
            unused_index_days=int(_get("HYBRIDDB_UNUSED_INDEX_DAYS", "7")),
            advice_days=int(_get("HYBRIDDB_ADVICE_DAYS", "7")),
            api_key=_get("LLM_API_KEY", ""),
            base_url=_get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/"),
            model=_get("LLM_MODEL", "openai/gpt-oss-120b"),
        )
