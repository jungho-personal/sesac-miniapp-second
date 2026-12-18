import re
from dataclasses import dataclass

_LECTURE = re.compile(r"^(\d+)일차\s+(.+)\.pdf$")


@dataclass(frozen=True)
class DocMeta:
    day: int | None
    title: str
    kind: str  # "강의" 또는 "안내"


def parse_filename(name: str) -> DocMeta:
    m = _LECTURE.match(name)
    if m:
        return DocMeta(day=int(m.group(1)), title=m.group(2), kind="강의")
    title = name[:-4] if name.lower().endswith(".pdf") else name
    return DocMeta(day=None, title=title, kind="안내")
