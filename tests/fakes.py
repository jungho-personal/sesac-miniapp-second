"""테스트용 가짜 모델. 실제 API 를 부르지 않는다."""

from langchain_core.messages import AIMessage


class FakeStructured:
    def __init__(self, owner, schema):
        self.owner, self.schema = owner, schema

    async def ainvoke(self, messages, config=None, **kwargs):
        self.owner.calls.append((self.schema.__name__, messages))
        result = self.owner.next_result(self.schema.__name__)
        if isinstance(result, Exception):
            raise result
        return result if isinstance(result, self.schema) else self.schema.model_validate(result)


class FakeModel:
    """정해 둔 응답을 차례로 돌려준다.

    structured: 스키마 이름 → 결과 목록 (마지막 결과는 되풀이)
    texts: ainvoke 가 돌려줄 글 목록 (마지막 글은 되풀이)
    """

    def __init__(self, structured=None, texts=None):
        self.structured = {k: list(v) for k, v in (structured or {}).items()}
        self.texts = list(texts or ["가짜 답"])
        self.calls = []

    def next_result(self, name):
        queue = self.structured[name]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def with_structured_output(self, schema, **kwargs):
        return FakeStructured(self, schema)

    def bind_tools(self, tools, **kwargs):
        return self

    async def ainvoke(self, messages, config=None, **kwargs):
        self.calls.append(("text", messages))
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        if isinstance(text, Exception):
            raise text
        return AIMessage(content=text)

    def count(self, name):
        return sum(1 for n, _ in self.calls if n == name)


class _FakeConn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakePool:
    """연결을 빌려주는 척만 한다."""

    def connection(self):
        return _FakeConn()
