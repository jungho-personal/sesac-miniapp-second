from indexing.chunking import Element, build_chunks, MAX_CHUNK_CHARS
from indexing.naming import DocMeta

META = DocMeta(day=8, title="예시 강의", kind="강의")
body = lambda n: "가나다라마 " * n   # 공백 제외 5n 자

def test_breadcrumb_sets_section_and_seq():
    els = [Element(1, "paragraph", "첫째 › 하나\n" + body(30)),
           Element(2, "paragraph", "첫째 › 하나\n" + body(30)),
           Element(3, "paragraph", "둘째 › 둘\n" + body(30))]
    cs = build_chunks(els, META)
    assert [(c.page, c.section, c.section_seq) for c in cs] == [(1, "첫째 › 하나", 1), (2, "첫째 › 하나", 1), (3, "둘째 › 둘", 2)]

def test_divider_page_becomes_section_name_not_chunk():
    cs = build_chunks([Element(1, "heading1", "셋째 마당"), Element(2, "paragraph", body(30))], META)
    assert len(cs) == 1 and cs[0].page == 2 and cs[0].section == "셋째 마당"

def test_copyright_lines_removed():
    cs = build_chunks([Element(1, "paragraph", body(30) + "\n© 2026 누구 · 무단 전재 및 재배포 금지")], META)
    assert "무단" not in cs[0].content

def test_long_page_is_split_and_keeps_page():
    cs = build_chunks([Element(1, "paragraph", "넷째 › 넷\n" + body(400))], META)
    assert len(cs) > 1 and {c.page for c in cs} == {1} and all(len(c.content) <= MAX_CHUNK_CHARS for c in cs)

def test_embed_text_prefix():
    c = build_chunks([Element(1, "paragraph", "첫째 › 하나\n" + body(30))], META)[0]
    assert c.embed_text.startswith("[8일차 · 예시 강의 · 첫째 › 하나]\n")

def test_table_stays_in_page_chunk():
    cs = build_chunks([Element(1, "paragraph", "첫째 › 하나\n" + body(20)), Element(1, "table", "<table><tr><td>값</td></tr></table>")], META)
    assert len(cs) == 1 and "<table>" in cs[0].content

def test_no_section_falls_back_to_title():
    assert build_chunks([Element(1, "paragraph", body(30))], META)[0].section == "예시 강의"


def test_markdown_heading_marks_stripped_from_section_names():
    els = [Element(1, "heading1", "# 다섯째 마당"),
           Element(2, "paragraph", "## 다섯째 › 다섯\n" + body(30))]
    cs = build_chunks(els, META)
    assert cs[0].section == "다섯째 › 다섯"
    cs2 = build_chunks([Element(1, "heading1", "# 여섯째 마당"), Element(2, "paragraph", body(30))], META)
    assert cs2[0].section == "여섯째 마당"


def test_footer_and_image_placeholders_dropped():
    els = [Element(1, "paragraph", "첫째 › 하나\n" + body(30)),
           Element(1, "figure", "![image](/image/placeholder)\n그림 속 글자"),
           Element(1, "footer", "바닥글 글자")]
    c = build_chunks(els, META)[0]
    assert "바닥글" not in c.content and "placeholder" not in c.content and "그림 속 글자" in c.content


def test_copyright_page_with_markdown_heading_is_skipped():
    els = [Element(1, "heading1", "# 저작권 안내"), Element(1, "list", body(40)),
           Element(2, "paragraph", body(30))]
    cs = build_chunks(els, META)
    assert [c.page for c in cs] == [2]


def test_ocr_style_breadcrumb_with_greater_than():
    els = [Element(1, "paragraph", "첫째 > 하나"), Element(1, "paragraph", body(30)),
           Element(2, "paragraph", "첫째 > 하나\n" + body(30))]
    cs = build_chunks(els, META)
    assert {c.section for c in cs} == {"첫째 › 하나"} and {c.section_seq for c in cs} == {1}


def test_code_line_with_greater_than_is_not_a_breadcrumb():
    cs = build_chunks([Element(1, "paragraph", "if a > b: return x\n" + body(30))], META)
    assert cs[0].section == "예시 강의" and "a > b" in cs[0].content


def test_divider_page_with_repeated_title_is_deduplicated():
    cs = build_chunks([Element(1, "heading1", "# 일곱째 마당"), Element(1, "paragraph", "일곱째 마당"),
                       Element(2, "paragraph", body(30))], META)
    assert cs[0].section == "일곱째 마당"


def test_breadcrumb_spacing_variants_are_one_section():
    els = [Element(1, "paragraph", "첫째 > 하나 둘\n" + body(30)),
           Element(2, "paragraph", "첫째 > 하나둘\n" + body(30))]
    cs = build_chunks(els, META)
    assert {c.section_seq for c in cs} == {1} and {c.section for c in cs} == {"첫째 › 하나 둘"}


def test_rule_lines_are_dropped():
    cs = build_chunks([Element(1, "paragraph", "---\n여덟째 마당"), Element(2, "paragraph", body(30))], META)
    assert cs[0].section == "여덟째 마당"
