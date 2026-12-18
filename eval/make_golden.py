"""골든셋 초안을 만든다. 실행: uv run python -m eval.make_golden --n 10

강의 청크에서 질문과 정답 초안을 뽑아 eval/golden.draft.json 에 쓴다.
초안은 사람이 원문과 대조해 고친 뒤 eval/golden.json 으로 저장해야 평가에 쓸 수 있다.
두 파일 모두 강의 내용이 들어 있으므로 git 에 올리지 않는다.
"""

import argparse
import json
import random
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from app.rag.prompts import NO_EVIDENCE

DRAFT = Path(__file__).parent / "golden.draft.json"
MIN_CHARS = 250  # 내용이 너무 적은 쪽은 문제로 쓰지 않는다

# 강의에서 다루지 않는 주제의 질문. 정해 둔 문장으로 답해야 한다.
OUT_OF_SCOPE = [
    "쿠버네티스에서 파드를 롤링 업데이트하는 명령어는 무엇인가?",
    "React 의 useEffect 훅에서 의존성 배열을 비워 두면 언제 실행되는가?",
]

SYSTEM = """[역할]
당신은 RAG 평가용 골든셋을 만드는 출제자입니다. 강의자료 한 쪽을 받아 질문 하나와 정답을 만듭니다.

[규칙]
- 수강생이 복습하며 실제로 물어볼 만한 질문을 만듭니다. "이 쪽에서", "위 자료에서" 같은 말은 쓰지 않습니다.
- 질문만 읽어도 무엇을 묻는지 분명해야 합니다. 이 쪽의 핵심 개념이나 용어의 뜻, 차이, 이유를 묻습니다.
- 정답은 주어진 내용만으로 쓰고, 한두 문장으로 씁니다. 내용에 없는 것은 보태지 않습니다.
- 저작권 안내, 목차, 일정, 과제 제출 방법처럼 개념이 아닌 내용뿐이면 usable 을 false 로 합니다.

[출력 형식]
question, expected_answer, usable 을 채웁니다."""


class Draft(BaseModel):
    question: str = Field(description="복습 질문 한 문장")
    expected_answer: str = Field(description="주어진 내용만으로 쓴 한두 문장의 정답")
    usable: bool = Field(description="개념을 묻는 문제로 쓸 수 있으면 true")


def pick_spread(rows: list[tuple], n: int, rng: random.Random) -> list[tuple]:
    """파일마다 고르게 돌아가며 n개를 고른다. rows 의 첫 값이 파일 이름이다."""
    by_file: dict[str, list[tuple]] = {}
    for r in rows:
        by_file.setdefault(r[0], []).append(r)
    for group in by_file.values():
        rng.shuffle(group)
    files = sorted(by_file)
    rng.shuffle(files)
    out = []
    while len(out) < n and any(by_file.values()):
        for f in files:
            if by_file[f] and len(out) < n:
                out.append(by_file[f].pop())
    return out


def main(argv: list[str] | None = None) -> int:
    from app.db.conn import connect
    from app.models import get_models

    ap = argparse.ArgumentParser(description="골든셋 초안 만들기")
    ap.add_argument("--n", type=int, default=10, help="강의자료 안 문항 수")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    with connect() as conn:
        rows = conn.execute(
            "SELECT d.file_name, c.day, c.page, c.section, c.content FROM chunks c "
            "JOIN documents d ON d.id = c.document_id WHERE d.kind = '강의' AND length(c.content) >= %s",
            (MIN_CHARS,),
        ).fetchall()
    rng = random.Random(args.seed)
    candidates = pick_spread([tuple(r) for r in rows], args.n * 2, rng)  # 못 쓰는 쪽을 대비해 넉넉히
    model = get_models().decision.with_structured_output(Draft)

    items = []
    for file_name, day, page, section, content in candidates:
        if len(items) >= args.n:
            break
        try:
            d = model.invoke([("system", SYSTEM), ("human", f"[섹션] {section}\n\n{content}")])
        except Exception as e:
            print(f"건너뜀({type(e).__name__}): {file_name} {page}쪽")
            continue
        if not d.usable or not d.question.strip() or not d.expected_answer.strip():
            continue
        items.append({
            "id": f"q{len(items) + 1:02d}", "question": d.question.strip(),
            "expected_answer": d.expected_answer.strip(), "expected_doc": file_name, "in_scope": True,
            "_review": {"page": page, "section": section, "source": content},  # 검수용. 평가에는 쓰지 않는다
        })
    for i, q in enumerate(OUT_OF_SCOPE, start=1):
        items.append({"id": f"x{i:02d}", "question": q, "expected_answer": NO_EVIDENCE,
                      "expected_doc": None, "in_scope": False})

    DRAFT.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"초안 {len(items)}문항을 {DRAFT} 에 썼습니다. 원문과 대조해 고친 뒤 golden.json 으로 저장하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
