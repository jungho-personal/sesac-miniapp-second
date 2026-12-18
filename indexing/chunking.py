"""파싱한 슬라이드 요소를 쪽 단위 청크로 만들고 섹션을 붙인다."""

import re
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from indexing.naming import DocMeta

MIN_PAGE_CHARS = 80
MAX_CHUNK_CHARS = 800
OVERLAP = 100

_COPYRIGHT_LINE = re.compile(r"무단\s*전재")
_MD_HEADING = re.compile(r"^#+\s*")
_IMAGE_LINE = re.compile(r"^!\[[^\]]*\]\([^)]*\)\s*$")
# 슬라이드 상단의 "섹션 › 소제목". OCR 은 › 를 > 로 읽기도 한다. 코드 줄과 헷갈리지 않게 기호를 제한한다.
_BREADCRUMB = re.compile(r"^([^<>›=:;(){}\[\]|]{1,40}?)\s*[›>]\s*([^<>›=:;(){}\[\]|]{1,40})$")
_RULE_LINE = re.compile(r"^-{3,}$")
_SKIP_CATEGORIES = {"footer", "header"}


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


def _plain(line: str) -> str:
    # 문서 파싱 결과가 마크다운이라 제목 줄 앞의 # 을 뗀다
    return _MD_HEADING.sub("", line.strip()).strip()


def _count(text: str) -> int:
    # 글자 수는 공백을 뺀 길이로 센다
    return len(re.sub(r"\s+", "", text))


def _breadcrumb(line: str) -> str | None:
    m = _BREADCRUMB.match(_plain(line))
    return f"{m.group(1).strip()} › {m.group(2).strip()}" if m else None


def _group_pages(elements: list[Element]) -> list[tuple[int, str]]:
    pages: dict[int, list[str]] = {}
    for e in elements:
        if e.category in _SKIP_CATEGORIES:
            continue
        pages.setdefault(e.page, []).append(e.text)
    return [(p, "\n".join(texts)) for p, texts in sorted(pages.items())]


def build_chunks(elements: list[Element], meta: DocMeta) -> list[Chunk]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=MAX_CHUNK_CHARS, chunk_overlap=OVERLAP)
    prefix = f"{meta.day}일차 · {meta.title}" if meta.day is not None else meta.title

    chunks: list[Chunk] = []
    section: str | None = None
    seq = 0

    for page, text in _group_pages(elements):
        lines = [
            ln for ln in text.split("\n")
            if not _COPYRIGHT_LINE.search(ln) and not _IMAGE_LINE.match(ln.strip())
            and not _RULE_LINE.match(ln.strip())
        ]
        first = next((ln for ln in lines if ln.strip()), "")
        if _plain(first).startswith("저작권 안내"):
            continue

        # 앞 3개의 비어 있지 않은 줄 안에서 "섹션 › 소제목" 줄을 찾는다
        crumb, crumb_idx, seen = None, None, 0
        for i, ln in enumerate(lines):
            if not ln.strip():
                continue
            seen += 1
            if seen > 3:
                break
            crumb = _breadcrumb(ln)
            if crumb:
                crumb_idx = i
                break

        if crumb_idx is not None:
            lines = lines[:crumb_idx] + lines[crumb_idx + 1:]
        content = "\n".join(lines).strip()
        chars = _count(content)

        if crumb is not None:
            # OCR 이 띄어쓰기를 다르게 읽어도 같은 섹션으로 본다
            if section is None or _count(crumb) != _count(section) or re.sub(r"\s+", "", crumb) != re.sub(r"\s+", "", section):
                seq += 1
                section = crumb
        elif chars < MIN_PAGE_CHARS:
            # 구분 쪽: 청크 없이 다음 쪽부터의 섹션 이름이 된다 (같은 글이 되풀이되면 한 번만)
            if chars:
                names = list(dict.fromkeys(_plain(ln) for ln in lines if ln.strip()))
                section = " ".join(names)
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
