"""테스트가 실제 `state/` 를 건드리지 않게 임시 경로로 돌리는 도우미.

고정댓글 큐·사람 할 일 큐는 실패를 남기는 것이 일이라, 테스트가 그대로 돌면 실제
운영 큐에 가짜 건이 쌓인다(2026-12-03 실제로 그랬다). 테스트는 이 가드를 쓰고,
가드 없이 큐에 닿는 경로를 만들지 않는다.
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager

from publish import human_tasks, pin_queue


@contextmanager
def isolated_state():
    """pin_queue·human_tasks 의 QUEUE/OPEN 을 임시 디렉터리로 돌린다."""
    modules = (pin_queue, human_tasks)
    saved = [(module, module.QUEUE, module.OPEN) for module in modules]
    tmpdir = tempfile.mkdtemp(prefix="shorts-state-")
    for module in modules:
        stem = module.__name__.rsplit(".", 1)[-1]
        module.QUEUE = os.path.join(tmpdir, f"{stem}.jsonl")
        module.OPEN = os.path.join(tmpdir, f"{stem}.json")
    try:
        yield tmpdir
    finally:
        for module, queue, open_path in saved:
            module.QUEUE, module.OPEN = queue, open_path


class StateGuardMixin:
    """unittest 클래스용 — setUp/tearDown 에서 가드를 켜고 끈다."""

    def setUp(self):        # noqa: D401 — 각 테스트 클래스가 super().setUp() 을 부른다
        self._state = isolated_state()
        self._state.__enter__()

    def tearDown(self):
        self._state.__exit__(None, None, None)
