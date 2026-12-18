"""골든셋으로 RAG 를 평가하고 검색 설정을 비교한다.

실행: uv run python -m eval.run_eval [--variants baseline,both] [--limit 3] [--no-judge]

- 문항마다 실제 그래프(분류 → 검색 → 답 → 근거 검증)를 돌려 답과 검색된 문서를 얻는다.
- 판사 모델(JUDGE_MODEL)이 RAGAS 지표 6개를 0~1 로 매긴다. 판사 호출에는 비용이 든다.
- 문서 밖 문항은 지표 대신 "정해 둔 문장으로 답했는가"만 본다(웹 보완은 끄고 잰다).
- 골든셋(eval/golden.json)과 결과(eval/results/)는 git 에 올리지 않는다.
"""

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from app.config import Settings, get_settings
from app.rag.prompts import NO_EVIDENCE

GOLDEN = Path(__file__).parent / "golden.json"
RESULTS = Path(__file__).parent / "results"
JUDGE_CONCURRENCY = 4

# 이름 → (하이브리드, 리랭킹, 섹션 확장)
VARIANTS = {
    "baseline": (False, False, False),
    "hybrid": (True, False, False),
    "rerank": (False, True, False),
    "both": (True, True, False),
    "both_expand": (True, True, True),
}
METRICS = ("faithfulness", "answer_relevancy", "answer_correctness",
           "context_precision", "context_recall", "context_relevancy")


def apply_variant(settings: Settings, name: str) -> Settings:
    hybrid, rerank, expand = VARIANTS[name]
    return settings.model_copy(update={"use_hybrid": hybrid, "use_rerank": rerank, "use_section_expand": expand})


def doc_hit(expected_doc: str | None, cited: list[dict]) -> bool | None:
    """기대한 파일이 검색에서 고른 쪽에 들어 있는가. 기대 파일이 없으면 None."""
    if not expected_doc:
        return None
    name = expected_doc.rsplit(".", 1)[0]
    for c in cited:
        label = f"{c['day']}일차 {c['title']}" if c.get("day") is not None else c["title"]
        if label == name:
            return True
    return False


async def with_retry(fn, attempts: int = 3, delay: float = 5.0):
    """일시적인 연결 오류에 대비해 몇 번 다시 시도한다."""
    for i in range(attempts):
        try:
            return await fn()
        except Exception:
            if i == attempts - 1:
                raise
            await asyncio.sleep(delay * (i + 1))


def summarize(rows: list[dict]) -> dict:
    out = {"failed_items": sum(1 for r in rows if r.get("error"))}
    rows = [r for r in rows if not r.get("error")]
    scoped = [r for r in rows if r["in_scope"]]
    for m in METRICS:
        vals = [r["scores"].get(m) for r in scoped if r["scores"].get(m) is not None]
        out[m] = round(sum(vals) / len(vals), 3) if vals else None
    hits = [r["hit"] for r in scoped if r.get("hit") is not None]
    out["doc_hit"] = round(sum(hits) / len(hits), 3) if hits else None
    outside = [r for r in rows if not r["in_scope"]]
    out["out_of_scope_refused"] = round(sum(bool(r.get("refused")) for r in outside) / len(outside), 3) if outside else None
    return out


def _metrics(judge):
    from deepeval.metrics import (
        AnswerRelevancyMetric,
        ContextualPrecisionMetric,
        ContextualRecallMetric,
        ContextualRelevancyMetric,
        FaithfulnessMetric,
        GEval,
    )
    from deepeval.test_case import LLMTestCaseParams as P

    common = {"model": judge, "async_mode": False, "include_reason": True}
    correctness = GEval(
        name="Answer Correctness",
        criteria=(
            "실제 답이 기대 답과 같은 사실을 말하는지 평가한다. 표현이 달라도 뜻이 같으면 맞다. "
            "기대 답의 핵심 사실을 빠뜨리거나 다른 사실을 말하면 점수를 낮춘다. "
            "기대 답에 없는 내용을 덧붙였더라도 틀린 내용이 아니면 크게 깎지 않는다."
        ),
        evaluation_params=[P.INPUT, P.ACTUAL_OUTPUT, P.EXPECTED_OUTPUT],
        model=judge,
        async_mode=False,
    )
    return {
        "faithfulness": lambda: FaithfulnessMetric(**common),
        "answer_relevancy": lambda: AnswerRelevancyMetric(**common),
        "answer_correctness": lambda: correctness,
        "context_precision": lambda: ContextualPrecisionMetric(**common),
        "context_recall": lambda: ContextualRecallMetric(**common),
        "context_relevancy": lambda: ContextualRelevancyMetric(**common),
    }


async def _judge(row: dict, item: dict, factories: dict, sem: asyncio.Semaphore) -> None:
    from deepeval.test_case import LLMTestCase

    case = LLMTestCase(
        input=item["question"], actual_output=row["answer"], expected_output=item["expected_answer"],
        retrieval_context=row["contexts"] or ["(검색된 문서 없음)"],
    )

    async def one(name: str):
        async with sem:
            try:
                metric = factories[name]()
                score = await metric.a_measure(case, _show_indicator=False)
                row["scores"][name] = round(float(score), 3)
                row["reasons"][name] = (getattr(metric, "reason", "") or "")[:500]
                row["cost"] += float(getattr(metric, "evaluation_cost", 0) or 0)
            except Exception as e:  # 지표 하나가 실패해도 나머지는 잰다
                row["scores"][name] = None
                row["reasons"][name] = f"측정 실패: {type(e).__name__}"

    await asyncio.gather(*(one(n) for n in METRICS))


async def run_variant(name: str, items: list[dict], base: Settings, pool, models, judge) -> list[dict]:
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from app.graph.build import build_graph

    graph = build_graph(models, apply_variant(base, name), pool, InMemorySaver())  # 웹 보완은 끈다
    sem = asyncio.Semaphore(JUDGE_CONCURRENCY)
    factories = _metrics(judge) if judge else None

    async def one(item: dict) -> dict:
        tries = iter(range(99))

        async def ask():
            # 다시 시도할 때는 대화 기록이 겹치지 않게 새 대화로 묻는다
            return await graph.ainvoke(
                {"messages": [HumanMessage(item["question"])]},
                {"configurable": {"thread_id": f"eval-{name}-{item['id']}-{next(tries)}"}},
            )

        try:
            out = await with_retry(ask)
        except Exception as e:  # 한 문항이 끝내 실패해도 평가 전체를 멈추지 않는다
            return {"id": item["id"], "in_scope": item["in_scope"], "question": item["question"],
                    "error": type(e).__name__, "scores": {}, "reasons": {}, "cost": 0.0, "hit": None}
        docs = out.get("documents") or []
        picked = set(out.get("picked") or [])
        row = {
            "id": item["id"], "in_scope": item["in_scope"], "question": item["question"],
            "answer": out["answer"], "route": out.get("route"),
            "top_similarity": round(float(out.get("top_similarity") or 0), 3),
            "contexts": [d["content"] for d in docs],
            "pages": [(d["day"], d["page"]) for d in docs],
            "refused": out["answer"] == NO_EVIDENCE,
            "hit": doc_hit(item.get("expected_doc"), [d for d in docs if d["chunk_id"] in picked] or docs),
            "scores": {}, "reasons": {}, "cost": 0.0,
        }
        if item["in_scope"] and factories:
            await _judge(row, item, factories, sem)
        return row

    rows = []
    for start in range(0, len(items), 3):  # 한 번에 3문항씩
        rows += await asyncio.gather(*(one(i) for i in items[start:start + 3]))
    return rows


def _print_table(summary: dict[str, dict]) -> None:
    cols = [*METRICS, "doc_hit", "out_of_scope_refused"]
    short = {"faithfulness": "Faith", "answer_relevancy": "AnsRel", "answer_correctness": "AnsCorr",
             "context_precision": "CtxPrec", "context_recall": "CtxRec", "context_relevancy": "CtxRel",
             "doc_hit": "DocHit", "out_of_scope_refused": "Refuse"}
    print(f"{'variant':<12}" + "".join(f"{short[c]:>9}" for c in cols))
    for name, s in summary.items():
        print(f"{name:<12}" + "".join(f"{'-' if s[c] is None else format(s[c], '.3f'):>9}" for c in cols))


async def amain(args) -> int:
    from app.db.conn import async_pool
    from app.models import get_models

    golden = Path(args.golden) if args.golden else GOLDEN
    if not golden.exists():
        print(f"{golden} 이 없습니다. eval.make_golden 으로 초안을 만들고 검수한 뒤 golden.json 으로 저장하세요.")
        return 1
    items = json.loads(golden.read_text(encoding="utf-8"))[: args.limit or None]
    names = [n.strip() for n in args.variants.split(",")] if args.variants else list(VARIANTS)
    unknown = [n for n in names if n not in VARIANTS]
    if unknown:
        print(f"모르는 변형입니다: {unknown}. 쓸 수 있는 이름: {list(VARIANTS)}")
        return 2

    settings = get_settings()
    judge = None
    if not args.no_judge:
        from deepeval.models import AnthropicModel

        judge = AnthropicModel(model=settings.judge_model, api_key=settings.anthropic_api_key)

    RESULTS.mkdir(exist_ok=True)
    path = Path(args.resume) if args.resume else RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    detail, summary = {}, {}
    if args.resume and path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        detail, summary = saved["detail"], saved["summary"]

    pool = async_pool(settings)
    await pool.open()
    try:
        for name in names:
            if name in detail:
                print(f"{name}: 저장된 결과를 씁니다", flush=True)
                continue
            rows = await run_variant(name, items, settings, pool, get_models(), judge)
            detail[name], summary[name] = rows, summarize(rows)
            # 설정 하나가 끝날 때마다 저장한다. 중간에 끊겨도 --resume 으로 이어 간다.
            path.write_text(json.dumps({"judge": settings.judge_model if judge else None, "summary": summary,
                                        "detail": detail}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{name}: {len(rows)}문항 완료(실패 {summary[name]['failed_items']}), "
                  f"판사 비용 약 ${sum(r['cost'] for r in rows):.2f} → {path}", flush=True)
    finally:
        await pool.close()
    print()
    _print_table(summary)
    print(f"\n문항별 결과: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="골든셋 평가")
    ap.add_argument("--variants", help="쉼표로 구분한 변형 이름. 비우면 전부")
    ap.add_argument("--limit", type=int, default=0, help="앞에서부터 N문항만")
    ap.add_argument("--golden", help="골든셋 파일. 비우면 eval/golden.json")
    ap.add_argument("--resume", help="이어서 채울 결과 파일. 이미 끝난 변형은 건너뛴다")
    ap.add_argument("--no-judge", action="store_true", help="판사 모델 없이 검색 적중과 거절만 잰다(비용 없음)")
    args = ap.parse_args(argv)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    return asyncio.run(amain(args))


if __name__ == "__main__":
    sys.exit(main())
