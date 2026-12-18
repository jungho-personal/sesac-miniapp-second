from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_INVITE_CODE = 12
ALLOWED_SCHEMAS = {"review", "review_dev"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True)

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
    # 아래 네 값은 골든셋 평가(2026-12-18, 12문항)로 정했다. README 의 "평가 결과" 참고.
    # 강의 안 질문의 유사도는 0.60 이상, 강의 밖 질문은 0.48 이하였다.
    min_similarity: float = 0.55
    use_hybrid: bool = True
    use_rerank: bool = True
    # 섹션 확장은 문서 수를 4개에서 11개로 늘려 Context Precision 을 0.93 에서 0.42 로 떨어뜨렸고
    # 정답률은 올리지 못했다. 다만 골든셋 문항이 한 쪽에서 나온 것이라 확장에 불리한 평가였다.
    use_section_expand: bool = False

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

    @field_validator("invite_code")
    @classmethod
    def _check_invite(cls, v: str) -> str:
        v = v.strip()
        if v and len(v) < MIN_INVITE_CODE:
            raise ValueError(f"invite_code 는 {MIN_INVITE_CODE}자 이상이어야 합니다(짐작하기 쉬운 코드 방지)")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
