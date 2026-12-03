"""코딩 에이전트 - 3장 하네스 빌드 · v0 → v0.5: 12줄 루프를 네 단계로 분해한다.

이 장에서 새로 생긴 것: 1장 v0 for 루프를 네 단계로 분리해 구조화한다
(gather→act→verify→loop). 새 기능은 거의 없다. 같은 일을 네 단계 이름의 함수로 나눠 구조를 드러낸 것이다.
1장의 불편: v0는 "12줄이 왜 도는지 이해 못 한 채" 복사·붙여넣기만 반복했다.

핵심: 에이전트 루프 = 수집→행동→검증→반복. 이 네 단계가 하네스의 심장이다.
     verify는 지금 자리표시자다 — 10장에서 진짜 게이트로 교체한다.
아직 파일 도구는 없다(8장). dispatch는 no-op 스텁이고,
요청 텍스트를 받아 제안 diff를 '텍스트'로만 낸다.

실행:  python ch03_loop.py "요청"
"""

import sys

import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()
SYSTEM = (
    "너는 코딩 에이전트다. 파일을 고치지 말고 제안 diff를 텍스트로만 낸다. "
    "파일을 봐야 하면 [도구: read 파일명] 한 줄로 요청하라. "
    "할 일을 다 했으면 마지막 줄에 DONE만 써라."
)


def ask(prompt: str) -> str:
    """루프의 유일한 LLM 호출 (도구 없음)."""
    reply = client.messages.create(
        model=MODEL,
        max_tokens=8192,  # thinking과 답을 합쳐 재는 상한이다
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )
    # 응답은 블록 목록이다. thinking 블록이 앞설 수 있어 텍스트만 고른다.
    return "".join(b.text for b in reply.content if b.type == "text")


# --- 1단계: 수집 — 지금까지 쌓인 관측을 하나의 프롬프트로 모은다 ---
def gather(s: dict) -> str:
    return (
        f"요청:\n{s['request']}\n\n"
        f"지금까지의 관측:\n{s['scratch'] or '(아직 없음)'}\n\n"
        "다음 할 일을 하라."
    )


# --- 2단계: 행동 — 모델을 부르고, 도구 호출이 있으면 디스패치한다 ---
def act(prompt: str, s: dict) -> str:
    reply = ask(prompt)
    print(f"[왕복]\n{reply}")  # v0의 매 턴 print — 왕복 횟수를 눈으로 센다
    s["scratch"] += "\n" + reply  # 관측 누적 (넘침의 씨앗 → 6장)
    s["done"] = reply.strip().endswith("DONE")  # 끝을 '모델이' 정한다
    dispatch(reply, s)
    return reply


# --- 도구 디스패치: 지금은 no-op 스텁. 진짜 파일 도구는 8장에서 등록한다 ---
def dispatch(reply: str, s: dict) -> None:
    if "[도구:" not in reply:
        return
    # 8장에서 이 자리가 read/write/run 실제 도구로 바뀐다.
    # 지금은 "도구를 불렀다"는 관측만 남기고 아무것도 실행하지 않는다.
    s["scratch"] += "\n[관측] 도구 미구현 — 8장에서 연결. 지금은 실행하지 않음."


# --- 3단계: 검증 — '끝났다'는 주장을 게이트에 통과시킨다 ---
def verify(s: dict) -> bool:
    return True  # 10장에서 진짜 게이트(테스트·린트)로 교체


def loop(request: str, max_steps: int = 12) -> str:
    """수집→행동→검증→반복. 네 단계를 그대로 도는 루프 하나."""
    s = {"request": request, "scratch": "", "done": False}
    last = ""
    for _ in range(max_steps):  # max_steps: 폭주 방지 안전 상한
        prompt = gather(s)  # 1단계: 수집
        last = act(prompt, s)  # 2단계: 행동 (+ 도구 디스패치)
        if s["done"] and verify(s):  # 3단계: 검증 통과해야 진짜 종료
            break  # 4단계: 반복 = 안 끝났으면 for 가 다시 돈다
    return last


def main() -> None:
    request = sys.argv[1]
    loop(request)  # 출력은 act가 왕복마다 이미 했다


if __name__ == "__main__":
    main()
