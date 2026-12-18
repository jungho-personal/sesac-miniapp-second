"""그래프의 노드들이 함께 읽고 쓰는 값."""

from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


class GraphState(TypedDict, total=False):
    messages: Annotated[list, add_messages]  # 대화 기록 (체크포인터가 thread_id 별로 저장)
    summary: str  # 오래된 대화의 요약
    route: str  # day_summary | lecture_qa | other | web
    day: int | None
    query: str  # 앞 대화를 반영해 다시 쓴 질문
    documents: list[dict]  # 답 쓰기에 넘기는 근거. n 은 [근거 n] 의 번호
    picked: list[int]  # 검색에서 고른 쪽의 chunk_id
    top_similarity: float
    cited: list[dict]  # 답에 실제로 쓰인 근거 (화면의 "근거 보기")
    web_sources: list[dict]  # 웹 근거 {title, url}
    answer: str
    grounded: bool
    missing: bool  # 답이 질문의 일부를 강의자료에서 찾지 못했다고 밝혔는가
    retry_count: int
