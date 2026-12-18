from indexing.naming import parse_filename

def test_lecture_file():
    m = parse_filename("10일차 Tool Calling.pdf")
    assert (m.day, m.title, m.kind) == (10, "Tool Calling", "강의")

def test_two_files_same_day():
    assert parse_filename("1일차 과정 소개.pdf").day == 1

def test_notice_file():
    m = parse_filename("[기관]과정 커리큘럼.pdf")
    assert (m.day, m.title, m.kind) == (None, "[기관]과정 커리큘럼", "안내")
