"""코딩 에이전트 - 4장 하네스 빌드 · 그래프 모드: 루프 ↔ 결정론적 워크플로 모드 전환.

이 장에서 새로 생긴 것: 한 요청을 (a)결정론적 워크플로 그래프(계획→초안→검토)
                     또는 (b)모델 자유 루프로 돌리는 초소형 러너 하나.
앞 장의 불편: 3장 자유 루프는 "통제하기 어렵다" — 순서를 고정할 수 없었다.

핵심: 그래프와 루프의 차이는 오직 edges 함수 하나. 나머지(노드·러너·ask)는 공유.
     → "루프는 노드 하나에 자기 자신으로 돌아오는 에지를 가진 그래프다."
3장의 검증(verify) 자리표시자를 그대로 이어받는다 — 10장에서 진짜 게이트로.
아직 파일 도구는 없다(8장). 요청 텍스트를 받아 제안 diff를 '텍스트'로만 낸다.

실행:  python ch04_graph.py "요청" [graph|loop]
"""

import sys

import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()
SYSTEM = (
    "너는 코딩 에이전트다. 파일을 직접 고치지 말고 제안 diff를 텍스트로만 낸다."
)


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
    prompt = (  # 수집: 요청 + 지금까지의 관측
        f"요청:\n{s['request']}\n지금까지:\n{s['scratch']}\n"
        "다음 할 일을 하고, 끝나면 마지막 줄에 DONE만 써라."
    )
    reply = ask(prompt)  # 행동
    s["scratch"] += "\n" + reply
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
    return s


def main() -> None:
    request = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "graph"
    state = {"request": request, "step": 0, "scratch": "", "done": False}
    # ↓ 결정론적 워크플로와 에이전트 전환은 이 한 줄뿐이다
    edges = graph_edges if mode == "graph" else loop_edges
    final = run(edges, state)
    print(final.get("draft") or final["scratch"])


if __name__ == "__main__":
    main()
