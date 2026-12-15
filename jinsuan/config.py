import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr


ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseModel):
    api_key: SecretStr = Field(repr=False)
    model: str = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"
    data_dir: Path

    @classmethod
    def load(cls, root: Path = ROOT, credential_file: Path | None = None):
        local = dotenv_values(root / ".env")
        fallback = credential_file or os.environ.get("JINSUAN_CREDENTIAL_ENV_FILE") or local.get("JINSUAN_CREDENTIAL_ENV_FILE")
        prior = dotenv_values(fallback) if fallback else {}
        values = {**prior, **local, **os.environ}
        key = values.get("DEEPSEEK_API_KEY")
        if not key:
            raise ValueError("请设置 DEEPSEEK_API_KEY 或 JINSUAN_CREDENTIAL_ENV_FILE")
        data_dir = Path(values.get("JINSUAN_DATA_DIR", "data"))
        return cls(
            api_key=SecretStr(key),
            model=values.get("DEEPSEEK_MODEL") or "deepseek-flash",
            base_url=values.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
            data_dir=data_dir if data_dir.is_absolute() else root / data_dir,
        )
