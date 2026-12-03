# AI 에이전트 워크플로 엔지니어링 — 실습 코드

『AI 에이전트 워크플로 엔지니어링: 단일 호출에서 자율 루프까지, 하네스 설계와 구현』(한빛미디어)의 실습 코드입니다.

1장의 12줄 루프에서 시작해 15장의 완성된 하네스까지, 장마다 기능을 하나씩 더해 가는 코딩 에이전트입니다. 프레임워크는 쓰지 않습니다.

## 준비

```bash
python --version          # 3.11 이상
pip install anthropic     # 의존성은 이것 하나뿐이다. 나머지는 표준 라이브러리
export ANTHROPIC_API_KEY=...
```

8장부터는 코딩 에이전트가 명령도 직접 실행합니다. 10장의 검증 게이트가 쓰는 세 도구를 미리 설치해 두세요.

```bash
pip install pytest ruff mypy
```

## 파일

실습 코드는 `examples/coding_partner/`에 있습니다. `chNN_*.py`는 해당 장이 끝난 시점을 고정한 스냅샷이고, 각 파일이 그 시점의 하네스 전체를 담고 있어 하나만 내려받아도 실행할 수 있습니다.

| 파일 | 장 | 이 장에서 더하는 것 | 실행 |
|---|---|---|---|
| `ch01_v0.py` | 1장 | 모델을 호출하는 최소 루프 | `python ch01_v0.py "요청"` |
| `ch03_loop.py` | 3장 | 12줄 루프를 네 단계로 분해 | `python ch03_loop.py "요청"` |
| `ch04_graph.py` | 4장 | 그래프 모드: 루프 ↔ 결정론적 워크플로 전환 | `python ch04_graph.py "요청" [graph\|loop]` |
| `ch06_compactor.py` | 6장 | 컴팩터 | `python ch06_compactor.py "요청" [graph\|loop]` |
| `ch08_tools.py` | 8장 | 도구 레지스트리 | `python ch08_tools.py "요청" [graph\|loop]` |
| `ch10_verifier.py` | 10장 | 검증 게이트 | `python ch10_verifier.py "요청" [graph\|loop]` |
| `ch13_policy.py` | 13장 | 정책 게이트 | `python ch13_policy.py "요청" [graph\|loop]` |
| `ch15_harness.py` | 15장 | 완성된 하네스(감사 로그, 저장·재개, 되돌리기) | `python ch15_harness.py "요청" [graph\|loop]` |

파일은 책에서 '하네스 빌드' 절이 있는 여덟 장에만 있습니다. 나머지 장(2·5·7·9·11·12·14장)은 하네스에 코드를 더하지 않는 장이라 파일이 없습니다. 그래서 스냅샷 첫머리의 독스트링에 적힌 "앞 장의 불편"에서 '앞 장'은 바로 앞 번호의 장이 아니라 '하네스 빌드' 절이 있는 직전 장을 뜻합니다(8장 파일이면 6장, 13장 파일이면 10장).

15장 파일은 중단한 자리에서 이어서 실행할 수 있습니다.

```bash
python ch15_harness.py --resume
```

## 책을 따라 직접 만들어 가려면

1장에서 스냅샷을 `partner.py`로 복사해 두고, 장마다 이 파일에 기능을 하나씩 추가합니다.

```bash
cd examples/coding_partner
cp ch01_v0.py partner.py
python partner.py "요청"
```

본문에 스냅샷 이름이 나오면 그 파일을 바로 실행해 보라는 뜻이고, `partner.py`가 나오면 여러분이 작업해 온 파일을 가리킵니다.

## 실행하기 전에

- **8장부터는 코딩 에이전트가 실제로 파일을 수정합니다.** 삭제해도 무방한 테스트용 폴더에서 실행하세요. Git이 설정된 폴더면 더 좋습니다.
- **호출마다 비용이 발생합니다.** 루프 구조라서 한 번 실행할 때 모델을 여러 번 호출합니다. 상한은 코드에 고정되어 있고(`max_steps`), 그 상한이 왜 필요한지는 3장에서 다룹니다.

## 모델

모델은 파일마다 상수 한 곳에 지정해 두었습니다.

```python
MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
```

## 선택 심화

`examples/durable_execution/`은 15.2절에서 다루는 지속 실행의 최소 스케치입니다. 본문의 실습 코드에는 포함되지 않습니다.

```bash
python examples/durable_execution/demo_payment_tool.py
```
