"""코딩 에이전트: 8장 하네스 빌드 · 도구 레지스트리: 에이전트에 실행 도구를 부여 한다.

이 장에서 새로 생긴 것: read_file·write_file·run_command 세 도구와, 파이썬
                     시그니처에서 JSON 스키마를 뽑아 쓰는 레지스트리 하나.
앞 장의 불편: 6장에서는 이렇게 설명했다. — "이제 코딩 에이전트의 컨텍스트는 넘치지 않는다. 하지만
             여전히 여러분의 파일을 직접 수정하지는 못한다." 복사·붙여넣기는 1장부터 사람 몫이었다.

핵심: 도구 정의를 두 번 쓰지 않는다. 함수가 곧 스키마다(@tool + inspect).
     루프가 두 겹이 된다 — 바깥은 관측을 잇고, 안쪽은 도구를 다 쓸 때까지 돈다.
     안쪽 턴에서는 응답 블록을 '통째로' 되돌려 보낸다(thinking 블록까지).
6장 컴팩터와 3장 검증(verify) 자리표시자를 그대로 이어받는다 — 게이트는 10장.
쓰기와 실행은 작업 폴더와 허용 목록으로만 막아 둔다 — 정책 게이트는 13장.

실행:  python ch08_tools.py "요청" [graph|loop]
"""

import hashlib
import inspect
import json
import pathlib
import shlex
import subprocess
import sys

import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()
SYSTEM = (
    "너는 코딩 에이전트다. 추측하지 말고 read_file로 확인한 뒤 고쳐라. "
    "read_file은 JSON을 반환한다. complete가 false면 다음 offset으로 읽어라. "
    "write_file에는 방금 받은 sha256을 expected_sha256으로 넘겨라. "
    "새 파일만 expected_sha256을 NEW로 둔다. "
    "고친 게 도는지 볼 때는 run_command를 쓴다. "
    "작업이 길어지면 확정된 결정과 남은 할 일을 NOTES.md에 적어 둬라. "
    "도구가 없는 호출이면 제안 diff를 텍스트로만 낸다. "
    "할 일을 다 했으면 마지막 줄에 DONE만 써라."
)

COMPACT_LIMIT = 2000
KEEP_TAIL = 2
TURN = "\n--- 턴 ---\n"

# --- 이 장의 증분 ① 도구가 살 수 있는 울타리 ---
# 8장의 안전선은 둘뿐이다. 경로는 작업 폴더 안, 명령은 허용 목록 안.
# 승인·거부는 13장 정책 게이트가, 감사는 15.2절이 가져간다.
WORKDIR = pathlib.Path.cwd()
ALLOWED = ("pytest", "ruff", "mypy", "ls", "cat")
MAX_HOPS = 6  # 한 턴 안에서 도구를 몇 번까지 쓸 수 있나(폭주 상한)
OUT_LIMIT = 4000  # 도구 출력 상한. 안 걸면 파일 하나가 창을 다 먹는다
KEEP_RESULTS = 2  # 최근 몇 개의 도구 결과를 원문으로 남길지
REGISTRY: dict = {}  # 이름 -> 파이썬 함수 (실행할 때 쓴다)
TOOLS: list = []  # 같은 함수들의 JSON 스키마 (모델에 보낼 것)
JSON_TYPE = {str: "string", int: "integer", bool: "boolean"}


def file_sha(text: str) -> str:
    """파일 전체 내용의 SHA-256. 페이지마다 같은 값을 돌려 리비전을 고정한다."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dump_tool(payload: dict) -> str:
    """도구 결과는 문자열이므로 JSON으로 직렬화한다."""
    return json.dumps(payload, ensure_ascii=False)


def inside(path: str) -> pathlib.Path:
    """경로를 작업 폴더 안에 가둔다. '../' 하나면 홈 디렉터리가 열린다."""
    p = (WORKDIR / path).resolve()  # 심볼릭 링크까지 풀어 실제 위치를 본다
    if not p.is_relative_to(WORKDIR):
        raise ValueError(f"작업 폴더 밖이라 거절했다: {path}")
    return p


# --- 이 장의 증분 ② 레지스트리: 파이썬 함수 하나가 곧 도구 하나다 ---
def tool(fn):
    """@tool 한 줄로 등록한다. 스키마는 시그니처와 독스트링에서 뽑는다.

    스키마를 손으로 또 적으면 언젠가 함수와 어긋난다. 어긋난 스키마는
    조용히 틀린 인자를 부르고, 그 실패는 실행해 봐야 보인다.
    """
    params = inspect.signature(fn).parameters
    empty = inspect.Parameter.empty
    REGISTRY[fn.__name__] = fn
    TOOLS.append(
        {
            "name": fn.__name__,  # 함수 이름이 곧 도구 이름이다
            "description": inspect.getdoc(fn) or "",  # 독스트링이 곧 설명
            "input_schema": {
                "type": "object",
                "properties": {
                    k: {"type": JSON_TYPE.get(v.annotation, "string")}
                    for k, v in params.items()
                },
                # 기본값 없는 인자만 필수 — 시그니처가 이미 아는 사실이다
                "required": [
                    k for k, v in params.items() if v.default is empty
                ],
            },
        }
    )
    return fn


@tool
def read_file(path: str, offset: int = 0) -> str:
    """파일을 읽어 JSON으로 돌려준다. 경로는 작업 폴더 기준 상대 경로다.

    content는 offset부터 최대 OUT_LIMIT자. complete가 false면 잘린 것이다.
    sha256은 파일 전체의 지문이다. 고치기 전에 이 값을 기억해 write_file에
    expected_sha256으로 넘겨라. 기억이나 추측으로 내용을 지어내지 마라.
    """
    p = inside(path)
    if not p.is_file():
        raise FileNotFoundError(f"파일이 없다: {path}")
    text = p.read_text()
    size = len(text)
    if offset < 0 or offset > size:
        raise ValueError(f"offset {offset}이 파일 크기 {size} 밖이다")
    content = text[offset : offset + OUT_LIMIT]
    length = len(content)
    complete = offset + length >= size
    return dump_tool(
        {
            "path": path,
            "content": content,
            "offset": offset,
            "length": length,
            "next_offset": None if complete else offset + length,
            "complete": complete,
            "size": size,
            "sha256": file_sha(text),
        }
    )


@tool
def write_file(path: str, text: str, expected_sha256: str) -> str:
    """파일을 text로 통째로 쓴다. 기존 파일은 expected_sha256이 일치할 때만.

    새 파일은 expected_sha256을 NEW로 둔다. 이미 있는 파일에 NEW는 거절한다.
    읽은 뒤 다른 프로세스가 고쳤으면 sha가 달라져 거절된다. 먼저 read_file로
    다시 읽어라. 직전 내용은 .bak 하나로만 되돌릴 수 있다.
    """
    p = inside(path)
    if not p.exists():
        if expected_sha256 != "NEW":
            raise ValueError(
                "파일이 없다. 새 파일이면 expected_sha256을 NEW로 넘겨라"
            )
        p.write_text(text)
        return dump_tool(
            {
                "path": path,
                "written": len(text),
                "sha256": file_sha(text),
                "created": True,
            }
        )
    if expected_sha256 == "NEW":
        raise ValueError("이미 있는 파일이다. NEW로 덮어쓰지 않는다")
    current = p.read_text()
    digest = file_sha(current)
    if digest != expected_sha256:
        raise ValueError(
            "stale revision: 파일이 바뀌었다. read_file로 다시 읽어라"
        )
    warning = None
    if len(current) > OUT_LIMIT and len(text) < len(current):
        warning = "short_write"  # 거절하지 않는다. 모델·사람이 보고 판단한다
    p.with_suffix(p.suffix + ".bak").write_text(current)
    p.write_text(text)
    out = {
        "path": path,
        "written": len(text),
        "sha256": file_sha(text),
        "created": False,
    }
    if warning:
        out["warning"] = warning
    return dump_tool(out)


@tool
def run_command(command: str) -> str:
    """확인용 명령을 실행하고 JSON으로 돌려준다(pytest·ruff·mypy·ls·cat).

    고친 게 실제로 도는지 볼 때 쓴다. 그 밖의 명령은 거절한다.
    설치·삭제·git·네트워크는 이 도구로 할 수 없다. 종료 코드와
    stdout/stderr를 분리해 돌려 주니, 합쳐진 출력만 보지 마라.
    """
    parts = shlex.split(command)  # shell=True면 ';'와 '&&'가 되살아난다
    if not parts or parts[0] not in ALLOWED:
        return dump_tool(
            {
                "exit_code": -1,
                "stdout": "",
                "stderr": f"거절: {command} — 허용 목록만(정책은 13장)",
                "truncated": False,
                "timed_out": False,
            }
        )
    try:
        done = subprocess.run(  # 허용 목록 + 셸 없음, 이 둘이 8장의 방어 전부다
            parts, cwd=WORKDIR, capture_output=True, text=True, timeout=60
        )
    except subprocess.TimeoutExpired as e:
        out_s = (e.stdout or "")[:OUT_LIMIT]
        err_s = (e.stderr or "")[:OUT_LIMIT]
        return dump_tool(
            {
                "exit_code": -1,
                "stdout": out_s,
                "stderr": err_s,
                "truncated": False,
                "timed_out": True,
            }
        )
    stdout = done.stdout or ""
    stderr = done.stderr or ""
    truncated = len(stdout) > OUT_LIMIT or len(stderr) > OUT_LIMIT
    return dump_tool(
        {
            "exit_code": done.returncode,
            "stdout": stdout[:OUT_LIMIT],
            "stderr": stderr[:OUT_LIMIT],
            "truncated": truncated,
            "timed_out": False,
        }
    )


# --- 이 장의 증분 ③ 디스패치: 3.3절에서 뚫어 둔 자리에 실물을 끼운다 ---
def dispatch(block) -> dict:
    """tool_use 블록 하나를 실행해 tool_result 블록 하나로 만든다."""
    try:
        out, failed = REGISTRY[block.name](**block.input), False
    except Exception as e:  # 도구가 실패해도 죽지 않는다 — 실패도 관측이다
        out, failed = f"{type(e).__name__}: {e}", True
    return {
        "type": "tool_result",
        "tool_use_id": block.id,  # 이 짝이 어긋나면 API가 400으로 막는다
        "content": out,
        "is_error": failed,  # 실패를 숨기지 마라. 모델이 읽고 고쳐 쓴다
    }


# 6.2절에서 이름만 붙이고 8장에 넘긴 연산. 압축의 짝이다 — 요약 없이 지운다.
def clear_results(results: list) -> None:
    """오래된 도구 결과를 비운다. 파일 내용은 다시 읽으면 그만이다."""
    # 자를 자리는 앞에서 센다. 음수 인덱스는 0에서 뒤집힌다(6.2절과 같은 이유).
    cut = len(results) - KEEP_RESULTS
    if cut <= 0:
        return
    for block in results[:cut]:
        # messages 안의 그 블록과 같은 객체다. 여기서 비우면 거기서도 비워진다.
        block["content"] = "[비움 — 필요하면 다시 읽어라]"


def ask(prompt: str) -> str:
    """도구 없는 단일 호출. 도구를 안 주니 답은 반드시 텍스트다."""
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
    summary = ask(  # 요약은 도구 없는 ask로 — 요약하다 파일을 고치면 안 된다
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
    """도구를 다 쓸 때까지 도는 안쪽 루프. 여기까지가 어시스턴트 턴 하나다."""
    prompt = (  # 수집: 6장과 같은 프롬프트. 달라진 건 여기서부터의 왕복이다
        f"요청:\n{s['request']}\n지금까지:\n{s['scratch']}\n"
        "다음 할 일을 하고, 끝나면 마지막 줄에 DONE만 써라."
    )
    messages: list = [{"role": "user", "content": prompt}]
    results: list = []  # 이 턴이 만든 도구 결과 블록들(비우기 대상)
    text = ""
    for _ in range(MAX_HOPS):  # 행동: 도구를 다 쓸 때까지
        reply = client.messages.create(
            model=MODEL,
            max_tokens=8192,  # 한 왕복의 상한이다. 턴 전체가 아니다
            system=SYSTEM,
            messages=messages,
            tools=TOOLS,  # 도구를 주는 순간 답이 텍스트라는 보장이 사라진다
        )
        # 응답을 '통째로' 되돌려 보낸다. 텍스트만 다시 지어 넣으면 thinking
        # 블록이 빠지고, 도구 결과를 낼 때 API가 400으로 거절한다.
        messages.append({"role": "assistant", "content": reply.content})
        text = "".join(b.text for b in reply.content if b.type == "text")
        if reply.stop_reason != "tool_use":
            break  # 도구를 더 안 부른다 = 이 턴은 끝났다
        blocks = [dispatch(b) for b in reply.content if b.type == "tool_use"]
        # 한 턴에 여러 도구를 부를 수 있다. 결과는 '한 개의' user 메시지에
        # 모아 넣어야 한다 — 쪼개 보내면 병렬 호출이 조용히 줄어든다.
        messages.append({"role": "user", "content": blocks})
        results.extend(blocks)
        s["calls"] += len(blocks)
        clear_results(results)
    s["scratch"] += TURN + text  # 바깥이 기억하는 건 결과가 아니라 결론이다
    s["done"] = text.strip().endswith("DONE")  # 끝을 '모델이' 정한다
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
        compact(s)  # 노드 경계마다 예산을 확인한다 — 넘칠 때만 실제로 돈다
    return s


def main() -> None:
    request = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "graph"
    state = {
        "request": request,
        "step": 0,
        "scratch": "",
        "done": False,
        "compactions": 0,  # 예산이 도는 걸 눈으로 보려고 세어 둔다
        "folded": 0,  # 지금까지 요약으로 접은 원문 턴 수(표지에 찍힌다)
        "calls": 0,  # 실제로 실행된 도구 호출 수
    }
    edges = graph_edges if mode == "graph" else loop_edges
    final = run(edges, state)
    print(final.get("draft") or final["scratch"])
    print(
        f"\n[도구 {len(TOOLS)}개 · 호출 {final['calls']}회 · "
        f"압축 {final['compactions']}회 · 관측 {len(final['scratch'])}자]"
    )


if __name__ == "__main__":
    main()
