"""Gemini 분석·조사·작성과 문단 비교·승인을 LangGraph로 실행한다."""

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from time import perf_counter
from typing import TypedDict
from unicodedata import normalize
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import config
from gemini_agents import ANALYZE_PROMPT, Runtime, create_runtime, research, write_reply


class State(TypedDict, total=False):
    messages: list[str]
    interactive: bool
    analysis: dict
    pending: str
    status: str
    facts: dict
    reply: str
    decision: str


ID_PATTERN = re.compile(r"(?<![A-Za-z0-9])([DVP])[ \t]*-?[ \t]*([0-9]{1,9})(?![A-Za-z0-9])", re.I)
# '제9.9조'와 문장 끝의 '9.9.'를 허용하되 2.1.3의 일부를 조항으로 읽지 않는다.
ARTICLE_PATTERN = re.compile(r"(?<![\w.])(?:제[ \t]*)?([0-9]+\.[0-9]+)(?![0-9]|\.[0-9])")
DOCUMENT_INTENTS = {"recovery", "comparison", "snapshot", "history"}
DIFF_INTENTS = {"recovery", "comparison"}
ERROR_TEXT = {
    "unknown_document": "해당 문서 ID를 찾지 못했습니다. 문서 ID를 확인해 주세요.",
    "unknown_incident": "해당 문서에서 사고 직후 저장본을 찾지 못했습니다. 버전 ID를 확인해 주세요.",
    "unknown_version": "지정한 저장본을 찾지 못했습니다. 버전 ID를 확인해 주세요.",
    "invalid_version_chain": "저장 이력의 연결을 확인할 수 없어 비교를 보류했습니다.",
    "invalid_version_data": "저장본 형식 오류로 문서를 읽지 못했습니다.",
    "version_data_unavailable": "로컬 문서 이력 파일을 읽지 못했습니다.",
    "system_unavailable": "로컬 MCP 조회가 완료되지 않았습니다.",
    "missing_evidence": "지침 검색 또는 MCP 조회를 확인하지 못해 문서 판단을 보류했습니다.",
    "no_policy": "질문에 적용할 조항을 지침에서 찾지 못했습니다.",
}


class Log:
    def __init__(self, path: Path | None = None, *, brief: bool = False):
        self.path = path
        self.brief = brief

    def emit(self, event: str, **fields):
        line = json.dumps({"event": event, **fields}, ensure_ascii=False)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        if not self.brief:
            print(line, flush=True)
        elif event == "start":
            print(f"[실행] {fields['run_id']}  |  {fields['model']}  |  {fields['data']}", flush=True)
        elif event == "analysis":
            emotion = "불확실" if fields["uncertain"] else fields["emotion"]
            clue = f"  ·  “{fields['evidence']}”" if fields["evidence"] else ""
            print(f"[감정] {emotion}{clue}", flush=True)
        elif event == "rag_result":
            print(f"[RAG]  검색어  {fields['query']}", flush=True)
            for row in fields["articles"]:
                title = row["text"].partition("\n")[0]
                print(f"       {row['method']}  |  {row['source']}  |  {title}", flush=True)
        elif event == "mcp_call":
            print(f"[MCP]  {fields['tool']}({', '.join(fields['arguments'].values())})", flush=True)
        elif event == "mcp_result":
            result = fields["result"]
            if all(k in result for k in ("before", "incident", "latest")):
                print(f"       사고 전 {result['before']['version_id']}  →  직후 {result['incident']['version_id']}"
                      f"  →  최신 {result['latest']['version_id']}", flush=True)
        elif event == "comparison":
            print(f"[비교] 사고 변경 {', '.join(fields['affected']) or '없음'}"
                  f"  |  후속 편집 {', '.join(fields['later_edits']) or '없음'}"
                  f"  |  겹침 {', '.join(fields['overlap']) or '없음'}", flush=True)
        elif event in ("judgment", "finish"):
            label = "판정" if event == "judgment" else "종료"
            print(f"[{label}] {fields['status']}", flush=True)
        elif event in ("run_error", "mcp_error"):
            print(f"[오류] {fields['error_type']}", flush=True)


def canonical_id(label: str, number: str) -> str:
    return label.upper() + str(int(number)).zfill(2 if label.upper() == "P" else 3)


def verify_analysis(analysis: dict, messages: list[str]) -> tuple[dict, str]:
    """모델이 선택한 식별자를 입력에 실제로 나타난 값으로 제한한다."""
    message = normalize("NFKC", "\n".join(messages))
    present = {canonical_id(*match.groups()) for match in ID_PATTERN.finditer(message)}

    def source_id(value: str, prefix: str) -> str:
        match = ID_PATTERN.fullmatch(normalize("NFKC", value).strip())
        if not match:
            return ""
        result = canonical_id(*match.groups())
        return result if result.startswith(prefix) and result in present else ""

    analysis = dict(analysis)
    lost_version_context = False
    for field, prefix in (("document_id", "D"), ("version_id", "V"), ("expected_before", "V"), ("expected_latest", "V")):
        original = analysis[field]
        analysis[field] = source_id(original, prefix)
        if original and not analysis[field] and field.startswith("expected_"):
            lost_version_context = True
    for field in ("include", "exclude"):
        analysis[field] = list(dict.fromkeys(
            paragraph for value in analysis[field] if (paragraph := source_id(value, "P"))
        ))

    evidence = normalize("NFKC", analysis["evidence"]).strip()
    if analysis["emotion"] != "중립" and (not evidence or evidence not in message):
        analysis["uncertain"] = True
    analysis["evidence"] = evidence if evidence in message else ""
    analysis["style"] = (
        config.UNCERTAIN_STYLE if analysis["uncertain"] else config.STYLE_RULES[analysis["emotion"]]
    )

    intent = analysis["intent"]
    if intent == "catalog":
        analysis["document_id"] = ""
    if intent in DOCUMENT_INTENTS and not analysis["document_id"]:
        return analysis, "어느 문서인지 D001처럼 문서 ID를 입력해 주세요."
    if (intent in DIFF_INTENTS or (intent == "snapshot" and not analysis["use_latest"])) and not analysis["version_id"]:
        target = "사고 직후 저장본" if intent in DIFF_INTENTS else "열람할 저장본"
        return analysis, f"{target}의 ID를 V002처럼 입력해 주세요."
    if intent in DIFF_INTENTS | {"snapshot"}:
        selected = set(analysis["include"])
        omitted = set(analysis["exclude"])
        paragraphs = {identifier for identifier in present if identifier.startswith("P")}
        if analysis["unclear_scope"] or lost_version_context or selected & omitted or paragraphs - selected - omitted:
            return analysis, "지정할 버전 역할이나 문단의 포함·제외 범위를 확인해 주세요."
    return analysis, ""


async def call_mcp(server: StdioServerParameters, tool: str, arguments: dict, log: Log) -> dict:
    try:
        async with stdio_client(server) as (receive, send):
            async with ClientSession(receive, send) as session:
                info = await session.initialize()
                log.emit("mcp_connected", server=info.serverInfo.name, protocol=info.protocolVersion)
                log.emit("mcp_call", tool=tool, arguments=arguments)
                result = await session.call_tool(tool, arguments)
    except (OSError, ExceptionGroup) as error:
        log.emit("mcp_error", error_type=type(error).__name__)
        result = None
    payload = None
    if result is not None and not result.isError:
        payload = result.structuredContent
        if payload is None and len(result.content) == 1 and result.content[0].type == "text":
            try:
                payload = json.loads(result.content[0].text)
            except json.JSONDecodeError:
                pass
    if not isinstance(payload, dict):
        payload = {"error": "system_unavailable"}
    log.emit("mcp_result", result=payload)
    return payload


def compare_versions(versions: dict, include: list[str], exclude: list[str], *, preview: bool) -> dict:
    roles = ("before", "incident", "latest")
    before, incident, latest = (
        {row["paragraph_id"]: row["text"] for row in versions[role]["paragraphs"]}
        for role in roles
    )
    selected, excluded = set(include), set(exclude)
    all_ids = before.keys() | incident.keys() | latest.keys()
    accident = {p for p in before.keys() | incident.keys() if before.get(p) != incident.get(p)}
    after = {p for p in incident.keys() | latest.keys() if incident.get(p) != latest.get(p)}
    affected = (accident & (selected or accident)) - excluded
    restored = {p for p in affected if before.get(p) == latest.get(p)}
    remaining = affected - restored
    overlap = remaining & after
    unknown = (selected | excluded) - all_ids
    structural = (
        (list(before) != list(incident) and list(latest) != list(before))
        or any(p not in before or p not in latest for p in remaining)
    )
    restored_preview = None
    if preview and remaining and not (overlap or unknown or structural):
        restored_preview = [
            {**row, "text": before[row["paragraph_id"]]} if row["paragraph_id"] in remaining else row
            for row in versions["latest"]["paragraphs"]
        ]
    return {
        "document_id": versions["document_id"],
        "versions": {role: versions[role]["version_id"] for role in roles},
        "affected": sorted(affected), "later_edits": sorted(after), "restored": sorted(restored),
        "remaining": sorted(remaining), "overlap": sorted(overlap), "preserve": sorted(after - overlap),
        "unknown": sorted(unknown), "structural": structural,
        "changes": [
            {"paragraph_id": p, "before": before.get(p), "incident": incident.get(p), "latest": latest.get(p)}
            for p in sorted(affected | after)
        ],
        "preview": restored_preview,
    }


def judge(analysis: dict, investigation: dict) -> dict:
    articles = investigation["articles"]
    result = investigation["system"]
    intent = analysis["intent"]
    if (intent != "policy" and result is None) or (intent == "policy" and not investigation["searched"]):
        return {"status": "missing_evidence"}
    if result is not None and "error" in result:
        return {"status": result["error"]}
    if intent == "policy":
        found = {row["article"] for row in articles}
        missing = [n for n in investigation.get("requested_articles", ()) if n not in found]
        status = "policy_answer" if articles else "no_policy"
        if articles and missing:
            status = "partial_policy"
        return {"status": status, "articles": articles, "missing_articles": missing}
    if intent not in DIFF_INTENTS:
        if intent == "snapshot" and (analysis["include"] or analysis["exclude"]):
            snapshot = result["version"]
            existing = {row["paragraph_id"] for row in snapshot["paragraphs"]}
            if unknown := (set(analysis["include"]) | set(analysis["exclude"])) - existing:
                return {"status": "unknown_paragraph", "unknown": sorted(unknown)}
            relevant = [
                row for row in snapshot["paragraphs"]
                if (not analysis["include"] or row["paragraph_id"] in analysis["include"])
                and row["paragraph_id"] not in analysis["exclude"]
            ]
            result = {**result, "version": {**snapshot, "paragraphs": relevant}}
        return {"status": f"{intent}_answer", "system": result}
    if not set(config.REQUIRED_ARTICLES).issubset(row["article"] for row in articles):
        return {"status": "missing_evidence", "articles": articles}
    for role in ("before", "latest"):
        expected = analysis[f"expected_{role}"]
        if expected and expected != result[role]["version_id"]:
            return {"status": "version_mismatch", "role": role, "expected": expected, "found": result[role]["version_id"]}
    diff = compare_versions(result, analysis["include"], analysis["exclude"], preview=intent == "recovery")
    if diff["unknown"]:
        status = "unknown_paragraph"
    elif intent == "comparison":
        status = "comparison_answer"
    elif diff["overlap"] or diff["structural"]:
        status = "review_required"
    elif diff["preview"] is None:
        status = "already_restored" if diff["restored"] else "no_recovery_needed"
    else:
        status = "preview_ready"
    return {"status": status, "articles": articles, "comparison": diff}


def evidence_text(facts: dict, *, brief: bool = False) -> str:
    status = facts["status"]
    lines = []
    if status in ERROR_TEXT:
        lines.append(ERROR_TEXT[status])
    if facts.get("missing_articles"):
        lines.append("지침에서 찾을 수 없는 조항: " + ", ".join(facts["missing_articles"]))
    if status == "version_mismatch":
        label = "사고 전" if facts["role"] == "before" else "최신"
        lines.append(f"{label} 버전이 요청과 다릅니다. 요청 {facts['expected']} / 조회 {facts['found']}")
    if diff := facts.get("comparison"):
        if not brief:
            ids = diff["versions"]
            lines.append(f"{diff['document_id']} 저장본 · 사고 전 {ids['before']} / 사고 직후 {ids['incident']} / 최신 {ids['latest']}")
            for key, label in (("affected", "사고 변경"), ("later_edits", "후속 편집"), ("restored", "이미 복구"), ("overlap", "겹침")):
                lines.append(f"{label}: {', '.join(diff[key]) or '없음'}")
        lines.extend(
            f"{row['paragraph_id']} · 이전: {row['before'] or '(없음)'} / 직후: {row['incident'] or '(없음)'} / 최신: {row['latest'] or '(없음)'}"
            for row in diff["changes"]
            if not brief or diff["preview"] is None
        )
        if diff["preview"] is not None:
            lines.append("부분 복구 미리보기 (읽기 전용)")
            lines.extend(f"{row['paragraph_id']} {row['text']}" for row in diff["preview"])
        if diff["structural"]:
            lines.append("문단 추가·삭제 또는 순서 변경이 있어 팀원 확인이 필요합니다.")
    unknown = facts.get("unknown") or facts.get("comparison", {}).get("unknown")
    if unknown:
        lines.append("찾을 수 없는 문단: " + ", ".join(unknown))
    if system := facts.get("system"):
        if status == "catalog_answer":
            lines.extend(f"{doc['document_id']} {doc['title']}" for doc in system["documents"])
        elif status == "history_answer":
            lines.append(f"{system['document_id']} {system['title']} · 최신 {system['latest_version_id']}")
            lines.extend(f"{v['version_id']} {v['saved_at']} {v['editor']}" for v in system["versions"])
        elif status == "snapshot_answer":
            snapshot = system["version"]
            lines.append(f"{system['document_id']} {system['title']} · {snapshot['version_id']}")
            lines.extend(f"{row['paragraph_id']} {row['text']}" for row in snapshot["paragraphs"])
    if not brief or "comparison" not in facts:
        for row in facts.get("articles", []):
            lines.append(f"근거 · {row['source']} {row['article']}\n{row['text']}")
    return "\n".join(lines)


def build_graph(runtime: Runtime, server: StdioServerParameters, log: Log):
    async def analyze(state: State):
        raw = await runtime.analyzer.ainvoke([
            ("system", ANALYZE_PROMPT),
            ("user", "\n".join(state["messages"])),
        ])
        analysis, pending = verify_analysis(raw.model_dump(), state["messages"])
        status = "unsupported" if analysis["intent"] == "unsupported" else ("clarification" if pending else "research")
        log.emit("analysis", **analysis, pending=pending)
        return {"analysis": analysis, "status": status, "pending": pending}

    def clarify(state: State):
        value = interrupt({"target": "clarification", "prompt": state["pending"]})
        messages = state["messages"] + [value]
        log.emit("clarification", message=value)
        return {"messages": messages}

    async def investigate(state: State):
        analysis = state["analysis"]
        message = "\n".join(state["messages"])
        articles = tuple(dict.fromkeys(ARTICLE_PATTERN.findall(message))) if analysis["intent"] == "policy" else ()
        data = await research(runtime, analysis, message, articles, lambda name, args: call_mcp(server, name, args, log), log)
        data["requested_articles"] = articles
        facts = judge(analysis, data)
        if "comparison" in facts:
            log.emit("comparison", **facts["comparison"])
        log.emit("judgment", status=facts["status"])
        return {"facts": facts, "status": facts["status"]}

    async def write(state: State):
        facts = state["facts"]
        analysis = state["analysis"]
        writer_facts = {
            **facts, "emotion": "불확실" if analysis["uncertain"] else analysis["emotion"],
            "emotion_evidence": analysis["evidence"], "known_status": ERROR_TEXT.get(facts["status"], ""),
        }
        reply = await write_reply(runtime, "\n".join(state["messages"]), analysis["style"], writer_facts)
        log.emit("write", style=analysis["style"], reply=reply)
        evidence = evidence_text(facts, brief=log.brief)
        return {"reply": f"{reply}\n\n{evidence}" if evidence else reply}

    def approve(state: State):
        decision = interrupt({
            "target": "preview",
            "prompt": "미리보기의 검토 결과만 기록합니다. 승인(y) 또는 거절(n)을 입력해 주세요.",
        })
        if decision not in {"approve", "reject"}:
            raise ValueError("승인 또는 거절 입력이 필요합니다.")
        log.emit("approval", decision=decision, target="preview_only", writes_document=False)
        return {"status": "approved_mock" if decision == "approve" else "rejected_mock", "decision": decision}

    def route_analysis(state: State):
        if state["status"] == "research":
            return "investigate"
        if (
            state["status"] == "clarification" and state["interactive"]
            and len(state["messages"]) <= config.MAX_CLARIFICATIONS
        ):
            return "clarify"
        return END

    graph = StateGraph(State)
    for node in (analyze, clarify, investigate, write, approve):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "analyze")
    graph.add_conditional_edges("analyze", route_analysis, ["investigate", "clarify", END])
    graph.add_edge("clarify", "analyze")
    graph.add_edge("investigate", "write")
    graph.add_conditional_edges("write", lambda s: "approve" if s["status"] == "preview_ready" else END, ["approve", END])
    graph.add_edge("approve", END)
    return graph.compile(checkpointer=InMemorySaver())


def read_input(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return None


def read_decision(prompt: str) -> str | None:
    while True:
        answer = read_input(prompt + " ")
        if answer is None or answer in {"종료", "취소"}:
            return None
        if answer.lower() in {"y", "yes", "approve", "승인"}:
            return "approve"
        if answer.lower() in {"n", "no", "reject", "거절"}:
            return "reject"
        print("승인은 y, 거절은 n을 입력해 주세요.")


async def run(runtime: Runtime, args, message: str, *, interactive: bool) -> int:
    output = config.ROOT / "results"
    output.mkdir(exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    log = Log(output / f"{run_id}.jsonl", brief=getattr(args, "brief", False))
    data = args.data or (config.RESTORED_DATA if args.case == "restored" else config.BASE_DATA)
    started = perf_counter()
    log.emit("start", mode="vertex_ai", model=runtime.model_id, embedding=runtime.embed_model,
             run_id=run_id, case=args.case, data=data.name, message=message)
    server = StdioServerParameters(command=sys.executable, args=[str(config.ROOT / "mcp_server.py"), str(data.resolve())])
    graph = build_graph(runtime, server, log)
    cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": config.GRAPH_LIMIT}
    try:
        state = await graph.ainvoke({"messages": [message], "interactive": interactive}, cfg)
        while state.get("__interrupt__"):
            next_input = state["__interrupt__"][0].value
            log.emit("paused", target=next_input["target"])
            if next_input["target"] == "preview":
                print(f"\n{state['reply']}\n")
                value = args.decision or await asyncio.to_thread(read_decision, next_input["prompt"])
            else:
                value = await asyncio.to_thread(read_input, next_input["prompt"] + " ")
            if value is None or value in {"종료", "취소"}:
                log.emit("finish", status="no_decision" if next_input["target"] == "preview" else "cancelled")
                return 0
            state = await graph.ainvoke(Command(resume=value), cfg)
        status = state["status"]
        if status in {"approved_mock", "rejected_mock"}:
            print("읽기 전용 미리보기의 " + ("승인" if status == "approved_mock" else "거절") + "을 기록했습니다.")
        elif status == "clarification":
            print(state["pending"])
        elif status == "unsupported":
            print("문단 복구, 저장 이력이나 지침과 관련된 질문을 입력해 주세요.")
        else:
            print(f"\n{state['reply']}\n")
        log.emit("finish", status=status, seconds=round(perf_counter() - started, 3))
        return int(status in {"missing_evidence", "system_unavailable"})
    except Exception as error:
        log.emit("run_error", error_type=type(error).__name__, seconds=round(perf_counter() - started, 3))
        print("실행을 완료하지 못했습니다. Vertex AI 모델 접근 권한과 실행 기록의 오류 유형을 확인해 주세요.", file=sys.stderr)
        return 1


async def main(args):
    try:
        runtime = create_runtime(config.ROOT)
    except ValueError as error:
        print(f"Gemini 설정 오류 ({type(error).__name__}). .env와 모델 설정을 확인해 주세요.", file=sys.stderr)
        return 2
    if args.message is not None or args.case:
        message = args.message if args.message is not None else config.CASES[args.case]
        return await run(runtime, args, message, interactive=False)
    while True:
        message = await asyncio.to_thread(read_input, "질문> ")
        if message is None or message == "종료":
            return 0
        if message:
            await run(runtime, args, message, interactive=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Vertex AI 기반 협업 문서 문단 복구 에이전트")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--message", help="질문 한 건 실행")
    mode.add_argument("--case", choices=config.CASES, help="과제용 재현 사례 실행")
    mode.add_argument("--interactive", action="store_true", help="대화 모드 (기본)")
    parser.add_argument("--brief", action="store_true", help="터미널에 검색·조회 및 비교 결과를 요약하고 전체 기록은 JSONL에 보관")
    parser.add_argument("--decision", choices=("approve", "reject"), help="자동 실험에 넣을 미리보기 검토값")
    parser.add_argument("--data", type=Path, help="조회할 가상 문서 이력 JSON")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
