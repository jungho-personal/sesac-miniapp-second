import re
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from indexing.naming import DocMeta

MIN_PAGE_CHARS = 80
MAX_CHUNK_CHARS = 800
OVERLAP = 100

_COPYRIGHT_LINE = re.compile(r"무단\s*전재")
_BREADCRUMB = re.compile(r"^\S.*\S\s*›\s*\S.*$")
_MD_HEADING = re.compile(r"^#+\s*")


def _plain(line: str) -> str:
    # 문서 파싱 결과가 마크다운이라 제목 줄 앞의 # 을 뗀다
    return _MD_HEADING.sub("", line.strip()).strip()


@dataclass(frozen=True)
class Element:
    page: int
    category: str
    text: str


@dataclass(frozen=True)
class Chunk:
    page: int
    section: str
    section_seq: int
    content: str
    embed_text: str


def _count(text: str) -> int:
    # 글자 수는 공백을 뺀 길이로 센다
    return len(re.sub(r"\s+", "", text))


def _group_pages(elements: list[Element]) -> list[tuple[int, str]]:
    pages: dict[int, list[str]] = {}
    for e in elements:
        pages.setdefault(e.page, []).append(e.text)
    return [(p, "\n".join(texts)) for p, texts in sorted(pages.items())]


def build_chunks(elements: list[Element], meta: DocMeta) -> list[Chunk]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=MAX_CHUNK_CHARS, chunk_overlap=OVERLAP)
    prefix = f"{meta.day}일차 · {meta.title}" if meta.day is not None else meta.title

    chunks: list[Chunk] = []
    section: str | None = None
    seq = 0

    for page, text in _group_pages(elements):
        if text.lstrip().startswith("저작권 안내"):
            continue
        lines = [ln for ln in text.split("\n") if not _COPYRIGHT_LINE.search(ln)]

        # 앞 3개의 비어 있지 않은 줄 안에서 A › B 줄을 찾는다
        crumb_idx = None
        seen = 0
        for i, ln in enumerate(lines):
            if not ln.strip():
                continue
            seen += 1
            if seen > 3:
                break
            if _BREADCRUMB.match(_plain(ln)):
                crumb_idx = i
                break

        crumb = None
        if crumb_idx is not None:
            crumb = _plain(lines[crumb_idx])
            lines = lines[:crumb_idx] + lines[crumb_idx + 1:]
        content = "\n".join(lines).strip()
        chars = _count(content)

        if crumb is not None:
            if crumb != section:
                seq += 1
                section = crumb
        elif chars < MIN_PAGE_CHARS:
            # 구분 쪽: 청크 없이 다음 쪽부터의 섹션 이름이 된다
            if chars:
                section = " ".join(_plain(ln) for ln in lines if ln.strip())
                seq += 1
            continue

        if not content:
            continue

        name = section if section is not None else meta.title
        pieces = splitter.split_text(content) if chars > MAX_CHUNK_CHARS else [content]
        for piece in pieces:
            chunks.append(Chunk(
                page=page,
                section=name,
                section_seq=max(seq, 1),
                content=piece,
                embed_text=f"[{prefix} · {name}]\n{piece}",
            ))
    return chunks
