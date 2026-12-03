"""코딩 에이전트 - 15장 하네스 빌드 · 완성: 여섯 조각이 한 파일에 산다.

이 장에서 새로 생긴 것: 판정을 한 줄씩 남기는 감사 로그, 노드 경계마다
                     상태를 붓는 저장·재개, 묶음 되돌리기 undo — 고친 파일은 복원, 새로 만든 파일은 삭제.
앞 장의 불편: 13장에서는 두 문장을 남겼다 — "감사와 지속성은
             여기 없다", "되돌리기는 .bak 하나가 전부다".

핵심: 새 개념은 없다. 3장 네 단계는 여전히 넷이다.
     상태가 dict 하나였던 값을 여기서 받는다 — 지속성이 한 줄이다.
     감사 로그를 남기면 되돌릴 목록이 공짜로 딸려 온다.
     사람의 답이 둘에서 셋이 된다 — 실행·거부·중단.

실행:  python ch15_harness.py "요청" [graph|loop]
      python ch15_harness.py --resume    # 중단한 자리에서 이어 돌기
"""

import hashlib
import inspect
import json
import os
import pathlib
import shlex
import subprocess
import sys
import uuid
from datetime import UTC, datetime

import anthropic

MODEL = "claude-opus-5-5"  # 저비용 모델 교체: "claude-haiku-5-5"
client = anthropic.Anthropic()
SYSTEM = (
    "너는 코딩 에이전트다. 추측하지 말고 read_file로 확인한 뒤 고쳐라. "
    "read_file은 JSON을 반환한다. complete가 false면 다음 offset으로 읽어라. "
    "write_file에는 방금 받은 sha256을 expected_sha256으로 넘겨라. "
    "새 파일만 expected_sha256을 NEW로 둔다. "
    "고친 게 도는지 볼 때는 run_command를 쓴다. "
    "고치다 더 나빠졌으면 undo로 한 번에 되돌리고 다시 시작하라. "
    "작업이 길어지면 확정된 결정과 남은 할 일을 NOTES.md에 적어 둬라. "
    "도구가 없는 호출이면 제안 diff를 텍스트로만 낸다. "
    "할 일을 다 했으면 마지막 줄에 DONE만 써라."
)

COMPACT_LIMIT = 2000
KEEP_TAIL = 2
TURN = "\n--- 턴 ---\n"

# --- 8장 증분 ① 도구가 살 수 있는 울타리 ---
# 8장의 안전선은 둘뿐이다. 경로는 작업 폴더 안, 명령은 허용 목록 안.
# 이 장에서 그 바깥에 한 겹을 더 얹는다. 겹이 둘인 게 다층 방어다.
WORKDIR = pathlib.Path.cwd()
ALLOWED = ("pytest", "ruff", "mypy", "ls", "cat")
MAX_HOPS = 6  # 한 턴 안에서 도구를 몇 번까지 쓸 수 있나(폭주 상한)
OUT_LIMIT = 4000  # 도구 출력 상한. 안 걸면 파일 하나가 창을 다 먹는다
KEEP_RESULTS = 2  # 최근 몇 개의 도구 결과를 원문으로 남길지
# --- 10장 증분 ① 게이트 목록: verify가 돌 명령과 근거 없음 기준 ---
# 싼 검사부터 비싼 검사로. 린트가 깨졌으면 테스트를 돌릴 이유가 없다.
GATES = (("ruff check .", "린트"), ("mypy .", "타입"), ("pytest -q", "테스트"))
NO_TESTS = 5  # pytest 수집 0건. 실패가 아니라 근거 없음(NO_EVIDENCE)
# --- 13장 증분: 정책은 코드가 아니라 표다. 표에 없으면 거절이다 ---
POLICY = {
    "read_file": "allow",
    "write_file": "ask",
    "run_command": "ask",
    "undo": "ask",
}
READONLY = ("ls", "cat", "ruff", "mypy")  # 아무것도 안 바꾸는 명령
PROTECTED = ("test_", "conftest.py")  # 게이트의 근거는 게이트가 지킨다
REGISTRY: dict = {}  # 이름 -> 파이썬 함수 (실행할 때 쓴다)
TOOLS: list = []  # 같은 함수들의 JSON 스키마 (모델에게 보낼 것)
JSON_TYPE = {str: "string", int: "integer", bool: "boolean"}

# --- 15장 증분 ① 감사·저장·되돌리기가 쓰는 상수(다음 일곱 줄) ---
AUDIT = pathlib.Path("audit.jsonl")
STATE = pathlib.Path(".partner_state.json")
TOUCHED: list = []
CREATED: list = []  # 이 실행이 새로 만든 파일 — 되돌릴 원본이 없다
RUN_ID = uuid.uuid4().hex[:12]
POLICY_ID = "coding-partner-default"
POLICY_VERSION = "3"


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


def sh(parts: list) -> tuple[int, str]:
    """명령을 실행해 (종료 코드, 출력) 튜플로 반환한다. 모델용 run_command와 별개다."""
    # 명령은 GATES 상수에서만 온다 — 허용 목록이 필요 없다. 셸 없음만 유지한다.
    done = subprocess.run(
        parts, cwd=WORKDIR, capture_output=True, text=True, timeout=60
    )
    return done.returncode, (done.stdout + done.stderr)[:OUT_LIMIT]


# --- 15장 증분 ② 감사: 판정 하나를 한 줄로 남긴다 ---


def effect_class(name: str) -> str:
    """승인·감사에 쓰는 효과 분류."""
    return {
        "read_file": "READ",
        "write_file": "REVERSIBLE_WRITE",
        "run_command": "EXECUTE",
        "undo": "REVERSIBLE_WRITE",
    }.get(name, "UNKNOWN")


def redact_args(name: str, args: dict) -> dict:
    """감사·승인용. 파일 본문·비밀 원문은 남기지 않는다."""
    if name == "write_file":
        body = str(args.get("text", ""))
        sha = str(args.get("expected_sha256", ""))
        return {
            "path": args.get("path"),
            "text_length": len(body),
            "expected_sha256_prefix": sha[:8],
        }
    if name == "run_command":
        cmd = str(args.get("command", ""))
        return {"command_preview": cmd[:80], "command_length": len(cmd)}
    if name == "read_file":
        return {"path": args.get("path"), "offset": args.get("offset", 0)}
    out: dict = {}
    for k, v in args.items():
        lk = k.lower()
        if any(s in lk for s in ("key", "token", "password", "secret", "auth")):
            out[k] = "[redacted]"
        elif isinstance(v, str) and len(v) > 80:
            out[k] = f"[str len={len(v)}]"
        else:
            out[k] = v
    return out


def record(
    name: str,
    args: dict,
    verdict: str,
    why: str,
    ok: bool,
    approver: str = "policy",
) -> None:
    """감사 로그 한 줄. append-oriented이며 불변 저장소가 아니다.

    approver는 dispatch가 넘긴다. 사람 승인을 거쳤으면 "human",
    정책 표가 자동으로 판정했으면 "policy"다.
    """
    digest = hashlib.sha256(
        json.dumps(args, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    target = str(args.get("path") or args.get("command") or "")
    row = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": RUN_ID,
        "actor_id": "agent",
        "approver_id": approver,
        "tool": name,
        "target": target[:200],
        "args_redacted": redact_args(name, args),
        "args_digest": digest,
        "policy_id": POLICY_ID,
        "policy_version": POLICY_VERSION,
        "verdict": verdict,
        "reason_code": why[:120],
        "effect_class": effect_class(name),
        "ok": ok,
    }
    with AUDIT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- 15장 증분 ③ 저장·재개: save가 붓고 다음 start가 되살린다 ---
def save(s: dict) -> None:
    """원자적 체크포인트. tmp → fsync → replace. durable 완성이 아니다."""
    s["checkpoint_version"] = int(s.get("checkpoint_version") or 0) + 1
    s["saved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    s.setdefault("run_id", RUN_ID)
    s.setdefault("schema_version", 1)
    payload = {**s, "touched": list(TOUCHED)}
    tmp = STATE.with_suffix(STATE.suffix + ".tmp")
    data = json.dumps(payload, ensure_ascii=False)
    with tmp.open("w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE)


# --- 8장 증분 ② 레지스트리: 파이썬 함수 하나가 곧 도구 하나다 ---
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
    다시 읽어라. 원본은 이 실행에서 처음 고칠 때 .bak에 남고, undo가 한꺼번에 되돌린다.
    """
    p = inside(path)
    if not p.exists():
        if expected_sha256 != "NEW":
            raise ValueError(
                "파일이 없다. 새 파일이면 expected_sha256을 NEW로 넘겨라"
            )
        p.write_text(text)
        CREATED.append(path)  # 새 파일 — TOUCHED가 아니라 CREATED에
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
    if path not in TOUCHED:
        p.with_suffix(p.suffix + ".bak").write_text(current)
        TOUCHED.append(path)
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
                "stderr": f"거절: {command} — 허용 목록 밖(정책과 두 겹)",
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


# --- 15장 증분 ④ 되돌리기: 고친 파일은 복원하고 새로 만든 파일은 지운다 ---
@tool
def undo() -> str:
    """이 실행이 고친 파일을 전부 실행 시작 시점으로 되돌린다.
    새로 만든 파일(CREATED)은 원본이 없으니 지운다."""
    for path in TOUCHED:
        p = inside(path)
        p.write_text(p.with_suffix(p.suffix + ".bak").read_text())
    for path in CREATED:  # 새 파일 — .bak이 없다. 지우는 게 되돌림이다
        inside(path).unlink()
    files = ", ".join(TOUCHED + CREATED) or "(없음)"
    done = f"{len(TOUCHED)}개 되돌림, {len(CREATED)}개 생성 취소: {files}"
    TOUCHED.clear()
    CREATED.clear()
    return done


# --- 13장 증분의 승인과 판정: approve는 15장에서 답이 셋이 됐다 ---
def approve(name: str, args: dict) -> str:
    """ask 판정을 사람에게 넘긴다. 정규화된 효과만 보여 준다."""
    target = args.get("path") or args.get("command") or ""
    print(f"\n[승인 요청] actor=agent tool={name}")
    print(f"  target={target}")
    print(f"  effect={effect_class(name)}")
    print(f"  args={redact_args(name, args)}")
    answer = input("y=실행 / a=중단(이어 돌 수 있다) / 그 외=거부: ")
    return {"y": "allow", "a": "abort"}.get(answer.strip().lower(), "deny")


def decide(name: str, args: dict) -> tuple[str, str]:
    """실행 전에 판정만 한다. 부작용이 없어야 표를 믿을 수 있다."""
    path = str(args.get("path", ""))
    if name == "write_file" and any(k in path for k in PROTECTED):
        return "deny", f"{path}는 게이트의 근거다. 고치면 판정이 무의미해진다"
    if name == "run_command":
        try:
            head = shlex.split(str(args.get("command", "")))[:1]
        except ValueError as exc:
            return "deny", f"명령 해석 실패({exc}) — 따옴표를 닫아 다시 내라"
        if head and head[0] in READONLY:
            return "allow", f"{head[0]}은 아무것도 바꾸지 않는다"
    return POLICY.get(name, "deny"), f"{name}에 걸린 정책이다"


# --- 8장 증분 ③ 디스패치: 3.3절에서 뚫어 둔 자리에 실물을 끼운다 ---
def dispatch(block, s: dict) -> dict:
    """실행 직전에 판정하고, 통과한 것만 실행하고, 전부 기록한다."""
    verdict, why = decide(block.name, block.input)
    approver = "policy"  # 사람 손을 안 탄 판정은 전부 표의 몫이다
    if s.get("stopped"):
        verdict, why = "abort", "앞선 호출에서 중단됐다"
    elif verdict == "ask":
        verdict, why = approve(block.name, block.input), "사람이 판정했다"
        approver = "human"
    if verdict == "abort":
        s["stopped"] = True
    if verdict != "allow":
        s["blocked"] = s.get("blocked", 0) + 1
        out, failed = f"[정책 {verdict}] {why}", True
    else:
        try:
            out, failed = REGISTRY[block.name](**block.input), False
        except Exception as e:
            out, failed = f"{type(e).__name__}: {e}", True
    record(block.name, block.input, verdict, why, not failed, approver)
    return {
        "type": "tool_result",
        "tool_use_id": block.id,
        "content": out,
        "is_error": failed,
    }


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


# --- 10장 증분 ② 검증 게이트: '끝났다'는 주장을 판정에 통과시킨다 ---
def verify(s: dict) -> bool:
    """게이트를 돌린다. True면 성공 후보. 재시도 여부는 status가 본다.

    불리언만으로는 FAIL·NO_EVIDENCE·ERROR를 나눌 수 없다.
    상세 판정은 s["gate_verdict"]와 s["status"]에 남긴다.
    """
    for command, name in GATES:
        try:
            code, out = sh(shlex.split(command))
        except FileNotFoundError as e:
            s["gates"] += 1
            s["gate_verdict"] = "ERROR"
            s["status"] = "INCOMPLETE_GATE_ERROR"
            s["scratch"] += TURN + f"[게이트 {name}: ERROR]\n{e}"
            return False
        except subprocess.TimeoutExpired:
            s["gates"] += 1
            s["gate_verdict"] = "ERROR"
            s["status"] = "INCOMPLETE_GATE_ERROR"
            s["scratch"] += TURN + (
                f"[게이트 {name}: ERROR]\n60초 안에 끝나지 않았다."
            )
            return False
        # pytest exit 5 = 수집 0건. 실패가 아니라 근거 없음이다.
        if "pytest" in command and code == NO_TESTS:
            s["gates"] += 1
            s["gate_verdict"] = "NO_EVIDENCE"
            s["status"] = "INCOMPLETE_NO_EVIDENCE"
            s["scratch"] += TURN + (
                f"[게이트 {name}: NO_EVIDENCE]\n"
                "수집된 테스트가 없어 완료를 증명할 수 없다."
            )
            return False
        if code != 0:
            s["gates"] += 1
            s["gate_verdict"] = "FAIL"
            s["scratch"] += TURN + f"[게이트 {name}: FAIL]\n{out}"
            return False
    s["gate_verdict"] = "PASS"
    return True


# --- 6장 증분 컴팩터: 오래된 관측을 요약으로 접는다 ---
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
        if s.get("stopped"):  # 사람이 중단시켰다 — 왕복을 더 하지 않는다
            break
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
        blocks = [dispatch(b, s) for b in reply.content if b.type == "tool_use"]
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
    # 종료 상태면 더 돌지 않는다. DONE만으로 성공이 아니다.
    if str(s.get("status", "RUNNING")).startswith("INCOMPLETE"):
        return None
    if s.get("status") in ("SUCCEEDED", "ABORTED"):
        return None
    if not s["done"]:
        return agent
    ok = verify(s)
    # NO_EVIDENCE·ERROR는 verify가 status를 INCOMPLETE_*로 남긴다.
    if str(s.get("status", "")).startswith("INCOMPLETE"):
        return None
    if ok:
        s["status"] = "SUCCEEDED"
        return None
    return agent  # FAIL: 피드백을 넣고 다시 시도


def run(edges, s: dict, max_steps: int = 8) -> dict:
    """두 모드가 똑같이 쓰는 단 하나의 러너."""
    s.setdefault("status", "RUNNING")
    s.setdefault("gate_verdict", "")
    s.setdefault("stopped", False)
    s.setdefault("blocked", 0)
    for _ in range(max_steps):  # max_steps: 폭주 방지 안전 상한
        if str(s.get("status", "RUNNING")).startswith("INCOMPLETE"):
            break
        if s.get("status") in ("SUCCEEDED", "ABORTED"):
            break
        node = edges(s)
        if node is None:
            break
        s = node(s)
        compact(s)  # 노드 경계마다 예산을 확인한다 — 넘칠 때만 실제로 돈다
        save(s)
        if s.get("stopped"):
            s["status"] = "ABORTED"
            break
    else:
        if s.get("status") == "RUNNING":
            s["status"] = "INCOMPLETE_STEP_BUDGET"
    return s


def start(request: str, mode: str) -> dict:
    """새 상태를 만들거나 저장된 상태를 되살린다."""
    if request == "--resume":
        s = json.loads(STATE.read_text())
        TOUCHED.extend(s.pop("touched", []))
        s["stopped"] = False
        return s
    return {
        "request": request,
        "mode": mode,
        "step": 0,
        "scratch": "",
        "done": False,
        "stopped": False,
        "compactions": 0,
        "folded": 0,
        "calls": 0,
        "gates": 0,
        "blocked": 0,
        "status": "RUNNING",
        "gate_verdict": "",
        "run_id": RUN_ID,
        "schema_version": 1,
        "checkpoint_version": 0,
    }


def main() -> None:
    request = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "graph"
    state = start(request, mode)
    edges = graph_edges if state["mode"] == "graph" else loop_edges
    final = run(edges, state)
    print(final.get("draft") or final["scratch"])
    print(
        f"\n[도구 {len(TOOLS)}개 · 호출 {final['calls']}회 · "
        f"압축 {final['compactions']}회 · 게이트 {final['gates']}회 · "
        f"차단 {final.get('blocked', 0)}회 · 상태 {final.get('status', '?')} · "
        f"관측 {len(final['scratch'])}자]"
    )
    if final.get("stopped"):
        print("중단됨 — 같은 파일에 --resume 만 붙여 다시 실행하라")


if __name__ == "__main__":
    main()
