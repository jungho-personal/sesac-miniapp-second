"""답 생성 작업. 화면 연결과 따로 돌아서, 화면을 옮기거나 새로고침해도 끝까지 만든다.

서버 한 대(`--workers 1`)를 전제로 메모리에 둔다. 서버가 꺼지면 만들던 답은 사라진다.
"""

import asyncio
from typing import AsyncIterator, Callable


class AnswerJob:
    """한 대화에서 만드는 답 하나. 보낸 이벤트를 모아 두어 나중에 온 화면도 처음부터 받는다."""

    def __init__(self, on_done: Callable[[], None]):
        self._events: list[str] = []
        self._done = False
        self._changed = asyncio.Event()
        self._on_done = on_done
        self.task: asyncio.Task | None = None

    def start(self, source: AsyncIterator[str]) -> None:
        """source 가 내는 이벤트를 끝까지 모은다. 실패와 취소는 source 가 이벤트로 바꿔서 낸다."""
        self.task = asyncio.create_task(self._run(source))

    async def _run(self, source: AsyncIterator[str]) -> None:
        try:
            async for event in source:
                self._events.append(event)
                self._wake()
        finally:
            self.finish()

    def finish(self) -> None:
        if not self._done:
            self._done = True
            self._on_done()
            self._wake()

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()  # 기다리던 쪽만 깨우고 다음 변화를 새로 기다리게 한다

    async def follow(self) -> AsyncIterator[str]:
        """처음부터 지금까지의 이벤트를 내고, 끝날 때까지 이어서 낸다."""
        sent = 0
        while True:
            changed = self._changed
            while sent < len(self._events):
                sent += 1
                yield self._events[sent - 1]
            if self._done and sent == len(self._events):
                return
            if changed is self._changed:
                await changed.wait()


class AnswerJobs:
    def __init__(self):
        self._jobs: dict[str, AnswerJob] = {}

    def claim(self, thread_id: str) -> AnswerJob | None:
        """이 대화의 자리를 잡는다. 이미 만드는 중이면 None.

        검사와 등록 사이에 기다림(await)이 없어 동시에 보낸 질문도 하나만 통과한다.
        """
        if thread_id in self._jobs:
            return None
        job = AnswerJob(on_done=lambda: self._jobs.pop(thread_id, None))
        self._jobs[thread_id] = job
        return job

    def get(self, thread_id: str) -> AnswerJob | None:
        return self._jobs.get(thread_id)

    async def close(self) -> None:
        """서버를 끌 때 만들던 답을 멈춘다. DB 연결을 닫기 전에 불러야 횟수를 되돌릴 수 있다."""
        tasks = [j.task for j in list(self._jobs.values()) if j.task]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
