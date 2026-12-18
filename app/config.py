from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALLOWED_SCHEMAS = {"review", "review_dev"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str
    db_schema: str = "review_dev"
    upstage_api_key: str
    anthropic_api_key: str
    github_client_id: str = ""
    github_client_secret: str = ""
    invite_code: str = ""  # 비어 있으면 초대 코드 가입을 끈다
    admin_logins: str = ""  # 관리자 GitHub 아이디, 쉼표로 구분
    jwt_secret: str
    answer_model: str
    decision_model: str = "claude-haiku-5-5"
    judge_model: str = "claude-opus-5-5"
    embed_passage_model: str
    embed_query_model: str
    lecture_dir: str = ""
    frame_ancestors: str = "'self'"
    daily_question_limit: int = 100
    min_similarity: float = 0.3
    use_hybrid: bool = True
    use_rerank: bool = True
    use_section_expand: bool = True

    @field_validator("db_schema")
    @classmethod
    def _check_schema(cls, v: str) -> str:
        if v not in ALLOWED_SCHEMAS:
            raise ValueError("db_schema 는 review 또는 review_dev 만 쓸 수 있습니다")
        return v

    @field_validator("jwt_secret")
    @classmethod
    def _check_jwt(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("jwt_secret 은 32자 이상이어야 합니다")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
