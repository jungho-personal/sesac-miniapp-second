"""표 정의. 모든 이름을 스키마로 한정해 다른 앱의 표를 건드리지 않는다."""

from psycopg import sql

from app.config import ALLOWED_SCHEMAS

MIN_PGVECTOR = (0, 5, 0)  # HNSW 인덱스가 들어온 버전
EMBED_DIM = 1024

_TABLES = """
CREATE TABLE IF NOT EXISTS {users} (
    id serial PRIMARY KEY,
    github_id bigint UNIQUE NOT NULL,
    login text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS {allowed_logins} (
    login text PRIMARY KEY
);
ALTER TABLE {allowed_logins} ADD COLUMN IF NOT EXISTS blocked boolean NOT NULL DEFAULT false;
ALTER TABLE {allowed_logins} ADD COLUMN IF NOT EXISTS via text NOT NULL DEFAULT 'manual';
ALTER TABLE {allowed_logins} ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE {allowed_logins} ADD COLUMN IF NOT EXISTS github_id bigint;
CREATE UNIQUE INDEX IF NOT EXISTS allowed_logins_github_id_idx ON {allowed_logins} (github_id) WHERE github_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS {documents} (
    id serial PRIMARY KEY,
    file_name text NOT NULL,
    file_hash text UNIQUE NOT NULL,
    day int,
    title text NOT NULL,
    kind text NOT NULL,
    page_count int NOT NULL,
    embedding_model text NOT NULL,
    parsed jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS {chunks} (
    id serial PRIMARY KEY,
    document_id int NOT NULL REFERENCES {documents} (id) ON DELETE CASCADE,
    day int,
    page int NOT NULL,
    section text NOT NULL,
    section_seq int NOT NULL,
    content text NOT NULL,
    tokens tsvector,
    embedding vector(1024)
);
CREATE TABLE IF NOT EXISTS {conversations} (
    thread_id uuid PRIMARY KEY,
    user_id int NOT NULL REFERENCES {users} (id),
    title text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS {messages} (
    id serial PRIMARY KEY,
    thread_id uuid NOT NULL REFERENCES {conversations} (thread_id) ON DELETE CASCADE,
    role text NOT NULL,
    content text NOT NULL,
    sources jsonb,
    route text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS {quizzes} (
    id serial PRIMARY KEY,
    user_id int NOT NULL REFERENCES {users} (id),
    thread_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    score int
);
CREATE TABLE IF NOT EXISTS {quiz_questions} (
    id serial PRIMARY KEY,
    quiz_id int NOT NULL REFERENCES {quizzes} (id) ON DELETE CASCADE,
    seq int NOT NULL,
    kind text NOT NULL,
    question text NOT NULL,
    choices jsonb NOT NULL DEFAULT '[]',
    answer text NOT NULL,
    explanation text NOT NULL,
    source_chunk_id int,
    user_answer text,
    is_correct boolean
);
CREATE TABLE IF NOT EXISTS {usage_daily} (
    user_id int NOT NULL,
    day date NOT NULL,
    questions int NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON {chunks} USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tokens_idx ON {chunks} USING gin (tokens);
CREATE INDEX IF NOT EXISTS chunks_section_idx ON {chunks} (document_id, section_seq, page);
CREATE INDEX IF NOT EXISTS messages_thread_idx ON {messages} (thread_id, id);
CREATE INDEX IF NOT EXISTS conversations_user_idx ON {conversations} (user_id, updated_at DESC)
"""

TABLE_NAMES = (
    "users",
    "allowed_logins",
    "documents",
    "chunks",
    "conversations",
    "messages",
    "quizzes",
    "quiz_questions",
    "usage_daily",
)


def check_schema(schema: str) -> str:
    if schema not in ALLOWED_SCHEMAS:
        raise ValueError(f"허용되지 않은 스키마입니다: {schema!r}")
    return schema


def schema_statements(schema: str) -> list[sql.Composed]:
    """스키마와 표, 인덱스를 만드는 문장 목록."""
    check_schema(schema)
    names = {t: sql.Identifier(schema, t) for t in TABLE_NAMES}
    stmts = [sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))]
    for part in _TABLES.split(";"):
        if part.strip():
            stmts.append(sql.SQL(part.strip()).format(**names))
    return stmts


def parse_version(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in text.strip().split(".") if p.isdigit())
