"""코딩 에이전트 - 6장 하네스 빌드 · 컴팩터: 넘치기 전에 걷어 낸다.

이 장에서 새로 생긴 것: 관측(scratch)이 예산을 넘으면 오래된 앞부분만
                     LLM 한 번으로 요약해 갈아 끼우는 컴팩터 하나.
앞 장의 불편: 3.3절에서 심고 4장 「아키텍트 노트」가 예고한 문제 —
             scratch가 한 방향으로만 부풀어 결국 창을 넘긴다.

핵심: 최근 KEEP_TAIL턴은 원문으로 남기고, 그 앞만 요약으로 대체한다.
     압축은 공짜가 아니다 — 요약하는 순간 원본의 일부를 영영 버린다.
3장의 검증(verify) 자리표시자를 그대로 이어받는다 — 10장에서 진짜 게이트로.
아직 파일 도구는 없다(8장). 요청 텍스트를 받아 제안 diff를 '텍스트'로만 낸다.

실행:  python ch06_compactor.py "요청" [graph|loop]
"""

import sys

import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()
SYSTEM = (
    "너는 코딩 에이전트다. 파일을 직접 고치지 말고 제안 diff를 텍스트로만 낸다."
)

# 컨텍스트 예산. 토큰이 아니라 '글자 수'로 재는 이유 — 토크나이저 호출 없이
# stdlib만으로 재는 초급용 프록시다. 정확도보다 "언제 걷어낼지를 코드가
# 정한다"가 요점이다. 압축이 실행되는 걸 확인하려면 이 값을 400까지 낮춰 본다.
COMPACT_LIMIT = 2000
KEEP_TAIL = 2  # 최근 몇 턴은 요약하지 않고 원문 그대로 둔다
TURN = "\n--- 턴 ---\n"  # 관측을 턴 단위로 자르기 위한 경계


def ask(prompt: str) -> str:
    """모든 노드가 공유하는 단 하나의 LLM 호출 (도구 없음)."""
    reply = client.messages.create(
        model=MODEL,
        max_tokens=8192,  # thinking과 답을 합쳐 재는 상한이다
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )
    # 응답은 블록 목록이다. thinking 블록이 앞설 수 있어 텍스트만 고른다.
    return "".join(b.text for b in reply.content if b.type == "text")


# 3장에서 세운 검증 자리표시자 — 10장에서 진짜 게이트(테스트·린트)로 교체.
def verify(s: dict) -> bool:
    return True


# --- 이 장의 증분: 컴팩터. 예산을 넘으면 오래된 관측만 요약으로 갈아 끼운다 ---
def compact(s: dict) -> None:
    """앞부분만 요약으로 대체한다. 최근 KEEP_TAIL턴은 원문으로 남긴다."""
    if len(s["scratch"]) <= COMPACT_LIMIT:
        return
    # 맨 앞 빈 조각을 걸러야 한다. scratch가 구분자로 시작하기 때문이다.
    turns = [t for t in s["scratch"].split(TURN) if t]
    # 자를 자리는 앞에서 센다. turns[-KEEP_TAIL:]로 쓰면 KEEP_TAIL이 0일 때
    # 파이썬의 -0 == 0 때문에 '전부 요약'이 '전부 보존'으로 뒤집힌다.
    cut = len(turns) - KEEP_TAIL
    if cut <= 0:
        return  # 남길 턴이 전부라 접을 게 없다
    old, recent = turns[:cut], turns[cut:]
    summary = ask(  # 요약도 같은 ask 하나로 — 호출 경로를 늘리지 않는다
        "다음은 작업 이력이다. 뒤 턴이 이어서 일하도록 확정된 결정과 "
        "남은 할 일만 10줄 이내로 요약하라:\n" + TURN.join(old)
    )
    # 표지는 '접힌 원문 턴'만 센다. 직전 요약 덩어리는 턴이 아니라 요약이다.
    s["folded"] += len([t for t in old if not t.startswith("[요약")])
    s["scratch"] = TURN.join([f"[요약 {s['folded']}턴] {summary}", *recent])
    s["compactions"] += 1


# --- 노드: state -> state 함수 하나 ---
def plan(s: dict) -> dict:
    s["plan"] = ask(f"요청을 3단계 이하 계획으로 쪼개라:\n{s['request']}")
    return s


def draft(s: dict) -> dict:
    s["draft"] = ask(
        f"이 계획대로 변경안을 diff 형식 텍스트로 써라:\n{s['plan']}"
    )
    return s


def review(s: dict) -> dict:
    s["draft"] = ask(
        f"이 diff를 스스로 검토·정리해 최종본만 남겨라:\n{s['draft']}"
    )
    return s


def agent(s: dict) -> dict:
    """자유 루프의 '한 노드' = 3장 루프의 수집→행동(검증은 loop_edges)."""
    prompt = (  # 수집: 요청 + 지금까지의 관측(이미 압축됐을 수도 있다)
        f"요청:\n{s['request']}\n지금까지:\n{s['scratch']}\n"
        "다음 할 일을 하고, 끝나면 마지막 줄에 DONE만 써라."
    )
    reply = ask(prompt)  # 행동
    s["scratch"] += TURN + reply  # 턴 경계를 남겨야 나중에 앞부분만 자른다
    s["done"] = reply.strip().endswith("DONE")  # 끝을 '모델이' 정한다
    return s


# --- 에지: 다음 노드를 고르는 함수. 그래프와 루프는 여기서만 갈린다 ---
def graph_edges(s: dict):
    steps = [plan, draft, review]  # 고정 순서
    i = s["step"]
    s["step"] += 1
    return steps[i] if i < len(steps) else None


def loop_edges(s: dict):
    # 3장 루프: done이고 verify 통과해야 종료. 아니면 self-edge로 반복.
    return None if (s["done"] and verify(s)) else agent


def run(edges, s: dict, max_steps: int = 8) -> dict:
    """두 모드가 똑같이 쓰는 단 하나의 러너."""
    for _ in range(max_steps):  # max_steps: 폭주 방지 안전 상한
        node = edges(s)
        if node is None:
            break
        s = node(s)
        compact(s)  # 노드 경계마다 예산을 확인한다 — 넘칠 때만 실제로 실행된다
    return s


def main() -> None:
    request = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "graph"
    state = {
        "request": request,
        "step": 0,
        "scratch": "",
        "done": False,
        "compactions": 0,  # 압축 실행 횟수를 확인하기 위해 기록한다
        "folded": 0,  # 지금까지 요약으로 접은 원문 턴 수(표지에 찍힌다)
    }
    edges = graph_edges if mode == "graph" else loop_edges
    final = run(edges, state)
    print(final.get("draft") or final["scratch"])
    print(f"\n[압축 {final['compactions']}회 · 관측 {len(final['scratch'])}자]")


if __name__ == "__main__":
    main()
