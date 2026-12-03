"""코딩 에이전트 - 1장 v0: 단순히 모델을 호출하는 최소 루프.

이 장에서 새로 생긴 것: 요청을 받아 스스로 반복하는 최소 루프.
앞으로의 불편: 파일을 직접 수정할 수 없어 복사·붙여넣기가 계속 필요하고, 자유 루프는
             언제 끝날지·왜 그 경로인지 통제되지 않는다(→ 3장 해부, 4장 통제).

실행:  pip install anthropic && python ch01_v0.py "요청"
"""

import sys
import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()

scratch = "끝나면 마지막 줄에 DONE만 써라.\n" + sys.argv[1]
for _ in range(12):  # 최대 12번만 실행하도록 제한하지 않으면 무한 루프
    reply = client.messages.create(
        model=MODEL, max_tokens=8192,
        messages=[{"role": "user", "content": scratch}],
    )
    # 응답은 블록 목록이다. thinking 블록이 앞설 수 있어 텍스트만 추출한다.
    text = "".join(b.text for b in reply.content if b.type == "text")
    print(text)
    if text.strip().endswith("DONE"):
        break
    scratch += "\n" + text
