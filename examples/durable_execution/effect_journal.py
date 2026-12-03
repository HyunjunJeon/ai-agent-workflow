"""최소 effect journal — 부작용 전 intent, UNKNOWN 시 재조정.

본문 15.2 「아키텍트 노트」의 의사코드를 실행 가능한 형태로 옮긴 것이다.
체크포인트 파일 저장과 혼동하지 말 것.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path


@dataclass
class Effect:
    run_id: str
    step_id: str
    attempt: int
    idempotency_key: str
    tool_name: str
    args_digest: str
    effect_class: str
    status: str  # PLANNED|PREPARED|EXECUTING|SUCCEEDED|FAILED|UNKNOWN
    result_digest: str = ""
    reconciliation_status: str = ""
    prepared_at: str = ""
    started_at: str = ""
    completed_at: str = ""


@dataclass
class Journal:
    path: Path
    effects: list[Effect] = field(default_factory=list)

    def append(self, effect: Effect) -> None:
        self.effects.append(effect)
        self._flush()

    def update(self, effect: Effect) -> None:
        for i, e in enumerate(self.effects):
            if (
                e.run_id == effect.run_id
                and e.step_id == effect.step_id
                and e.attempt == effect.attempt
            ):
                self.effects[i] = effect
                self._flush()
                return
        raise KeyError("effect not found")

    def find(self, run_id: str, step_id: str) -> Effect | None:
        matches = [
            e
            for e in self.effects
            if e.run_id == run_id and e.step_id == step_id
        ]
        return matches[-1] if matches else None

    def _flush(self) -> None:
        self.path.write_text(
            "\n".join(
                json.dumps(asdict(e), ensure_ascii=False) for e in self.effects
            )
            + ("\n" if self.effects else ""),
            encoding="utf-8",
        )


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run_effect(
    journal: Journal,
    *,
    run_id: str,
    step_id: str,
    tool_name: str,
    args_digest: str,
    effect_class: str,
    execute: Callable[[], str],
    reconcile: Callable[[], str | None] | None = None,
    crash_after: str | None = None,
) -> Effect:
    """intent → prepare → execute. crash_after로 장애 구간을 시뮬한다."""
    existing = journal.find(run_id, step_id)
    if existing and existing.status == "SUCCEEDED":
        return existing  # 같은 논리 스텝 재실행 금지

    attempt = (existing.attempt + 1) if existing else 1
    key = f"{run_id}:{step_id}"
    effect = Effect(
        run_id=run_id,
        step_id=step_id,
        attempt=attempt,
        idempotency_key=key,
        tool_name=tool_name,
        args_digest=args_digest,
        effect_class=effect_class,
        status="PLANNED",
        prepared_at=now(),
    )
    journal.append(effect)

    effect.status = "PREPARED"
    journal.update(effect)
    if crash_after == "prepare":
        raise RuntimeError("crash after prepare")

    if existing and existing.status == "UNKNOWN" and reconcile:
        seen = reconcile()
        if seen is not None:
            effect.status = "SUCCEEDED"
            effect.result_digest = seen
            effect.reconciliation_status = "RECONCILED"
            effect.completed_at = now()
            journal.update(effect)
            return effect

    effect.status = "EXECUTING"
    effect.started_at = now()
    journal.update(effect)
    if crash_after == "executing":
        effect.status = "UNKNOWN"
        journal.update(effect)
        raise RuntimeError("crash during execute")

    result = execute()
    effect.status = "SUCCEEDED"
    effect.result_digest = result
    effect.completed_at = now()
    journal.update(effect)
    return effect


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]
