"""결제 도구 흉내 — crash window에서 이중 과금을 막는 최소 흐름."""

from __future__ import annotations

import hashlib
from pathlib import Path

from effect_journal import Journal, new_run_id, run_effect

LEDGER = Path("payments.jsonl")


def charge(order_id: str, amount: int) -> str:
    line = f"{order_id}:{amount}"
    LEDGER.write_text(
        (LEDGER.read_text() if LEDGER.exists() else "") + line + "\n",
        encoding="utf-8",
    )
    return hashlib.sha256(line.encode()).hexdigest()


def lookup(order_id: str) -> str | None:
    if not LEDGER.exists():
        return None
    for line in LEDGER.read_text().splitlines():
        if line.startswith(order_id + ":"):
            return hashlib.sha256(line.encode()).hexdigest()
    return None


def main() -> None:
    journal = Journal(Path("effects.jsonl"))
    run_id = new_run_id()
    step = "charge-1"
    args = "order-9:100"
    digest = hashlib.sha256(args.encode()).hexdigest()

    # 1) 정상 실행
    e1 = run_effect(
        journal,
        run_id=run_id,
        step_id=step,
        tool_name="charge",
        args_digest=digest,
        effect_class="PAYMENT",
        execute=lambda: charge("order-9", 100),
    )
    print("first", e1.status, e1.result_digest[:8])

    # 2) 같은 step 재시도 → 성공 기록만 돌려받고 이중 charge 없음
    e2 = run_effect(
        journal,
        run_id=run_id,
        step_id=step,
        tool_name="charge",
        args_digest=digest,
        effect_class="PAYMENT",
        execute=lambda: charge("order-9", 100),
    )
    print("retry", e2.status, "lines", len(LEDGER.read_text().splitlines()))


if __name__ == "__main__":
    main()
