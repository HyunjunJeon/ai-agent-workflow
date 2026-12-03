# durable_execution — 선택 심화 예제

15장의 실습 코드는 **노드 경계 체크포인트**까지만 간다.
외부 부작용의 intent 기록·재조정은 이 폴더의 최소 스케치다.

- 본문 전문 게재 없음
- 프레임워크 없음 (stdlib only)
- exactly-once를 주장하지 않음 — at-least-once + idempotency + reconcile

실행:

```bash
python examples/durable_execution/demo_payment_tool.py
```
