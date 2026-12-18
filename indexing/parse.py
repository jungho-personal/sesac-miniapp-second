"""Upstage Document Parse 로 PDF 를 요소(제목, 문단, 표, 차트, 그림)로 나눈다."""

from pathlib import Path

from langchain_upstage import UpstageDocumentParseLoader

from app.config import get_settings
from indexing.chunking import Element


def parse_pdf(path: Path) -> tuple[list[Element], dict]:
    """요소 목록과, DB 에 그대로 저장할 원본 결과를 돌려준다.

    - 표는 마크다운 표로, 차트와 그림은 설명 글로 받는다.
    - 이미지뿐인 PDF 도 OCR 로 글자를 읽는다(ocr="auto").
    - 긴 PDF 는 라이브러리가 10쪽씩 나눠 보내고 쪽 번호를 이어 붙인다.
    """
    loader = UpstageDocumentParseLoader(
        str(path),
        api_key=get_settings().upstage_api_key,
        split="element",
        output_format="markdown",
        ocr="auto",
        chart_recognition=True,
        coordinates=False,
    )
    docs = loader.load()
    raw = [
        {"page": d.metadata.get("page"), "category": d.metadata.get("category"), "text": d.page_content}
        for d in docs
    ]
    return elements_from_raw({"elements": raw}), {"elements": raw}


def elements_from_raw(parsed: dict) -> list[Element]:
    """저장해 둔 파싱 결과에서 요소를 다시 만든다(다시 파싱하지 않으려고)."""
    return [
        Element(page=int(e["page"]), category=str(e["category"]), text=e["text"])
        for e in parsed["elements"]
        if e.get("text") and e.get("page") is not None
    ]
