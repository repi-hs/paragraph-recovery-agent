"""수업용 LangGraph 골격을 협업 문서 부분 복구에 적용한 CLI."""

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict
from unicodedata import normalize
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import config
from config import analyze_emotion, classify_question, is_document_catalog, read_only_requested, requests_latest_snapshot
from rag_tools import search_policy


class State(TypedDict, total=False):
    message: str
    query: str
    intent: str
    emotion: str
    uncertain: bool
    style: tuple[str, ...]
    document_id: str
    incident_id: str
    version_id: str
    latest_snapshot: bool
    paragraph_ids: list[str]
    excluded_paragraph_ids: list[str]
    unclear_scope: bool
    version_constraints: dict[str, list[str]]
    version_mismatch: str
    list_documents: bool
    ambiguous_ids: bool
    interactive: bool
    articles: list[dict]
    versions: dict
    comparison: dict
    reply: str
    status: str


class Log:
    def __init__(self, path: Path):
        self.path = path

    def emit(self, event: str, **fields):
        line = json.dumps({"event": event, **fields}, ensure_ascii=False)
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")


def identifier_pattern(prefix: str) -> str:
    return rf"(?<![a-z0-9]){prefix}\s*-?\s*([0-9]+)(?![a-z0-9])"


def normalized_id(prefix: str, number: str, width: int) -> str:
    return prefix + number.lstrip("0").zfill(width)


def extract_ids(text: str, prefix: str, width: int) -> list[str]:
    matches = re.findall(identifier_pattern(prefix), normalize("NFKC", text), re.IGNORECASE | re.ASCII)
    return list(dict.fromkeys(normalized_id(prefix, number, width) for number in matches))


_INCIDENT_ROLE = r"(?:사고\s*(?:직후(?:\s*(?:의\s*)?(?:저장본|버전|본))?|버전)|덮어\s*쓴\s*(?:저장본|버전|직후))"
_BEFORE_ROLE = r"사고\s*(?:이전|전)(?:\s*(?:저장본|버전|본))?"
_LATEST_ROLE = r"(?:현재\s*(?:저장본|버전|본)|최신(?:\s*(?:저장본|버전|본))?)"
_SCOPE_JOIN = re.compile(r"\s*(?:[,，·/]|(?:이랑|과|와|랑|하고|및|그리고)\s*|,\s*(?:그리고\s*)?)\s*")
_SCOPE_ALTERNATIVE = re.compile(r"\s*(?:또는|혹은|아니면|이나|나)\s*")
_SCOPE_RANGE = re.compile(r"\s*(?:[-~–—]|부터|에서)\s*")
_SCOPE_CANDIDATES = re.compile(r"\s*(?:문단\s*)?(?:중(?:에서)?|가운데)\s*")
_EXCLUSION_BEFORE = re.compile(
    r"(?:제외|보존|유지)(?:할\s*(?:문단|대상|것|건)|\s*대상)(?:은|는|이|가)?\s*[:=]?\s*$"
)
_EXCLUSION_AFTER = re.compile(
    r"\s*(?:번\s*)?(?:(?:의\s*)?(?:문단|단락|문장|부분)\s*)?(?:에는|에서|은|는|을|를|이|가|도|만|에)?\s*"
    r"(?:(?:모두|전부|우선|일단|당장은|그냥|지금은)\s*)*"
    r"(?:제외|빼(?:고|줘|라|[. !?]|$)|빼\s*(?:줘|주|고)|뺀|말고|아니[라며]|아닌|"
    r"건드리지\s*(?:말|않)|건들지\s*말|손대지\s*(?:말|않)|"
    r"그대로\s*(?:두|둬|놔|유지|보존|남겨)|유지|보존|(?:내버려|냅|놔)\s*(?:두|둬)|남겨\s*(?:두|둬|줘)|"
    r"복구\s*(?:하)?지\s*(?:말|않)|"
    rf"{config.RESTORE_NEGATION})"
)
_UNRESOLVED_PARAGRAPH = re.compile(
    r"(?:첫|두|세|넷|마지막|맨\s*(?:앞|끝)|[0-9]+\s*(?:번째|번))\s*(?:번째\s*)?(?:문단|단락)"
)
_REFERENCE_CORRECTION = re.compile(r"정정|잘못\s*(?:말|입력)|(?:ID|버전)[은는을를]?\s*바꿔", re.IGNORECASE)


def version_ids_with_role(query: str, role: str) -> set[str]:
    identifier = identifier_pattern("V")
    # The role can introduce the ID or follow it as its subject or topic.
    before = rf"{role}(?:\s*(?:ID|이|가|은|는))?\s*[:=]?\s*{identifier}"
    after = rf"{identifier}\s*(?:이|가|은|는)?\s*{role}"
    return {
        normalized_id("V", number, 3)
        for pattern in (before, after)
        for number in re.findall(pattern, query, re.IGNORECASE)
    }


def resolve_ids(query: str) -> dict[str, str]:
    query = normalize("NFKC", query)
    documents = extract_ids(query, "D", 3)
    versions = extract_ids(query, "V", 3)
    incidents = version_ids_with_role(query, _INCIDENT_ROLE)
    other_versions = version_ids_with_role(query, _BEFORE_ROLE) | version_ids_with_role(query, _LATEST_ROLE)
    incident = versions[0] if len(versions) == 1 and (incidents or not other_versions) else ""
    if len(versions) > 1:
        if len(incidents) == 1 and incidents.isdisjoint(other_versions) and set(versions) - incidents <= other_versions:
            incident = next(iter(incidents))
    return {
        "document_id": documents[0] if len(documents) == 1 else "",
        "incident_id": incident,
        "version_id": versions[0] if len(versions) == 1 else "",
    }


def version_constraints(query: str) -> dict[str, list[str]]:
    query = normalize("NFKC", query)
    return {
        kind: sorted(ids)
        for kind, role in (("before", _BEFORE_ROLE), ("latest", _LATEST_ROLE))
        if (ids := version_ids_with_role(query, role))
    }


def paragraph_scope(text: str) -> dict:
    """Identify explicit targets and exclusions before the recovery decision."""
    text = normalize("NFKC", text)
    mentions = list(re.finditer(identifier_pattern("P"), text, re.IGNORECASE | re.ASCII))
    selected: list[str] = []
    excluded: list[str] = []
    candidates: set[str] = set()
    unclear = bool(_UNRESOLVED_PARAGRAPH.search(text))
    index = 0
    while index < len(mentions):
        first = index
        alternatives = False
        while index + 1 < len(mentions):
            between = text[mentions[index].end():mentions[index + 1].start()]
            if _SCOPE_ALTERNATIVE.fullmatch(between):
                alternatives = True
            elif not _SCOPE_JOIN.fullmatch(between):
                unclear |= bool(_SCOPE_RANGE.fullmatch(between))
                break
            index += 1
        previous_end = mentions[first - 1].end() if first else 0
        next_start = mentions[index + 1].start() if index + 1 < len(mentions) else len(text)
        before = text[previous_end:mentions[first].start()]
        after = text[mentions[index].end():next_start]
        ids = [normalized_id("P", item[1], 2) for item in mentions[first:index + 1]]
        if _SCOPE_CANDIDATES.match(after):
            candidates.update(ids)
        else:
            unclear |= alternatives
            group = excluded if _EXCLUSION_BEFORE.search(before) or _EXCLUSION_AFTER.match(after) else selected
            group.extend(ids)
        index += 1
    if candidates and (not selected or not set(selected) <= candidates):
        unclear = True
    return {
        "paragraph_ids": list(dict.fromkeys(selected)),
        "excluded_paragraph_ids": list(dict.fromkeys(excluded)),
        "unclear_scope": unclear or bool(set(selected) & set(excluded)),
    }


def analyze_message(message: str) -> dict:
    emotion, uncertain, query = analyze_emotion(message)
    ids = resolve_ids(message)
    documents = extract_ids(message, "D", 3)
    versions = extract_ids(message, "V", 3)
    intent = classify_question(query, has_ids=bool(documents or versions))
    return {
        "query": query,
        "intent": intent,
        "emotion": emotion,
        "uncertain": uncertain,
        "style": config.STYLE_RULES[emotion],
        "ambiguous_ids": len(documents) > 1 or (
            len(versions) > 1 and (intent == "snapshot" or not ids["incident_id"])
        ),
        "list_documents": intent == "history" and not documents and is_document_catalog(query),
        "latest_snapshot": intent == "snapshot" and not versions and requests_latest_snapshot(query),
        "version_constraints": version_constraints(message) if intent in {"comparison", "recovery"} else {},
        **(paragraph_scope(message) if intent == "recovery" else {"paragraph_ids": extract_ids(message, "P", 2)}),
        **ids,
    }


def missing_id_fields(state: State) -> list[str]:
    if state["intent"] in {"comparison", "recovery"}:
        return [field for field in ("document_id", "incident_id") if not state[field]]
    if state["intent"] == "snapshot":
        fields = [] if state["document_id"] else ["document_id"]
        if not state["latest_snapshot"] and not state["version_id"]:
            fields.append("version_id")
        return fields
    if state["intent"] == "history" and not state["list_documents"] and not state["document_id"]:
        return ["document_id"]
    return []


def id_prompt(fields: list[str]) -> str:
    labels = {"document_id": "문서 ID", "incident_id": "사고 직후 버전 ID", "version_id": "조회할 저장본의 버전 ID"}
    if len(fields) == 2:
        return f"문서 ID와 {labels[fields[1]]}를 각각 하나씩 알려 주세요."
    return f"{labels[fields[0]]}를 하나 알려 주세요."


def compare_versions(
    versions: dict,
    selected: list[str] | None = None,
    excluded: list[str] | None = None,
    *,
    include_preview: bool = True,
) -> dict:
    before, incident, latest = (versions[key]["paragraphs"] for key in ("before", "incident", "latest"))
    before_text, incident_text, latest_text = (
        {row["paragraph_id"]: row["text"] for row in rows}
        for rows in (before, incident, latest)
    )
    old_ids = before_text.keys() | incident_text.keys()
    omitted = set(excluded or ())
    affected = sorted(key for key in old_ids
                      if before_text.get(key) != incident_text.get(key) and (not selected or key in selected)
                      and key not in omitted)
    missing = sorted((set(selected or ()) | omitted) - old_ids - latest_text.keys())
    later_edits = sorted(key for key in incident_text.keys() | latest_text.keys()
                         if incident_text.get(key) != latest_text.get(key))
    restored = [key for key in affected if before_text.get(key) == latest_text.get(key)]
    remaining = set(affected) - set(restored)
    overlap = sorted(remaining.intersection(later_edits))
    before_order = list(before_text)
    incident_order = list(incident_text)
    structural_change = before_order != incident_order and list(latest_text) != before_order
    preview = None
    if include_preview and remaining and not overlap and not structural_change and not missing:
        preview = [
            {**row, "text": before_text[row["paragraph_id"]]} if row["paragraph_id"] in remaining else row
            for row in latest
        ]
    return {
        "affected": affected, "later_edits": later_edits, "restored": restored,
        "overlap": overlap, "structural_change": structural_change, "preview": preview, "missing_paragraphs": missing,
        "incident_order_changed": before_order != incident_order,
        "later_order_changed": incident_order != list(latest_text),
    }


def render_reply(state: State) -> str:
    terminal = {
        "unknown_document": "해당 문서 ID를 찾지 못했습니다. 문서 ID를 확인해 주세요.",
        "unknown_incident": "해당 문서에서 사고 직후 버전을 찾지 못했습니다. 버전 ID를 확인해 주세요.",
        "unknown_version": "해당 문서에서 요청한 저장본을 찾지 못했습니다. 버전 ID를 확인해 주세요.",
        "invalid_version_chain": "사고 전·직후·최신본의 저장 이력을 확인할 수 없어 복구 판단을 보류합니다.",
        "system_unavailable": "버전 조회에 실패해 복구 판단을 보류합니다. 로컬 MCP 서버와 가상 데이터 파일을 확인해 주세요.",
        "policy_unavailable": "복구 지침을 읽지 못해 판단을 보류합니다. 지침 파일을 확인해 주세요.",
        "no_policy": "이 질문에 적용할 문단 복구 지침을 찾지 못했습니다. 문단 복구, 버전 이력 또는 승인·거절 절차를 물어봐 주세요.",
        "clarify_scope": "복구할 문단 범위를 하나로 정하기 어렵습니다. 포함하거나 제외할 문단 ID를 명시해 주세요.",
        "clarify_version_context": "사고 전 또는 최신본으로 지정한 버전이 여러 개입니다. 각 역할의 버전 ID를 하나씩 확인해 주세요.",
        "cancelled": "복구 미리보기 요청을 중단했습니다.",
    }
    if state["status"] in {"missing_ids", "clarification"}:
        return id_prompt(missing_id_fields(state))
    if state["status"] == "no_policy" and state["intent"] == "policy":
        numbers = config.requested_policy_articles(state["query"])
        if numbers:
            return f"복구 지침에서 요청한 조항({', '.join(numbers)})을 찾지 못했습니다."
    if state["status"] == "version_context_mismatch":
        return f"{state['version_mismatch']} 사용할 데이터와 버전 ID를 확인해 주세요."
    if state["status"] in terminal:
        return terminal[state["status"]]
    if state["status"] == "policy_answer":
        answers = [f"{item['text']}\n근거: {item['source']} {item['article']}" for item in state["articles"]]
        found = {item["article"] for item in state["articles"]}
        missing = [number for number in config.requested_policy_articles(state["query"]) if number not in found]
        if missing:
            answers.append(f"복구 지침에서 {', '.join(missing)} 조항을 찾지 못했습니다.")
        return "\n\n".join(answers)
    if state["status"] == "history_answer":
        versions = state["versions"]
        if "documents" in versions:
            items = "\n".join(f"{item['document_id']} {item['title']}" for item in versions["documents"])
            return f"조회 가능한 문서\n{items}" if items else "조회 가능한 문서가 없습니다."
        items = "\n".join(f"{item['version_id']} · {item['saved_at']} · {item['editor']}"
                          for item in versions["versions"])
        return f"{versions['document_id']} {versions['title']}의 최신본은 {versions['latest_version_id']}입니다.\n저장 이력\n{items}"
    if state["intent"] == "snapshot":
        version = state["versions"]["version"]
        contents = {row["paragraph_id"]: row["text"] for row in version["paragraphs"]}
        paragraphs = state["paragraph_ids"] or list(contents)
        lines = [f"{state['versions']['document_id']} {version['version_id']} 저장본 · {version['saved_at']} · {version['editor']}"]
        for key in paragraphs:
            lines.append(f"{key}: {contents[key]}" if key in contents else f"{key} 문단은 이 저장본에 없습니다.")
        return "\n".join(lines)

    result = state["comparison"]
    versions = state["versions"]
    before, incident, latest = (versions[key] for key in ("before", "incident", "latest"))
    sources = ", ".join(f"{item['source']} {item['article']}" for item in state["articles"])
    source_line = f"근거: {sources} / {before['version_id']} → {incident['version_id']} → {latest['version_id']}"
    remaining = [key for key in result["affected"] if key not in result["restored"]]
    preserved = sorted((set(result["later_edits"]) - set(result["overlap"]) - set(result["restored"]))
                       | set(state.get("excluded_paragraph_ids", [])))
    preserved_text = ", ".join(preserved) or "별도 후속 편집 없음"
    if state["status"] == "comparison_answer":
        fields = [
            f"사고로 바뀐 문단: {', '.join(result['affected']) or '없음'}.",
            f"사고 이후 편집: {', '.join(result['later_edits']) or '없음'}.",
            f"같은 문단의 후속 편집 겹침: {', '.join(result['overlap']) or '없음'}.",
        ]
        if result["incident_order_changed"]:
            fields.append("사고 전과 직후의 문단 순서 또는 구성이 다릅니다.")
        if result["later_order_changed"]:
            fields.append("사고 직후와 최신본의 문단 순서 또는 구성이 다릅니다.")
        paragraphs = state["paragraph_ids"] or sorted(set(result["affected"] + result["later_edits"]))
        previous, overwritten, current = (
            {row["paragraph_id"]: row["text"] for row in item["paragraphs"]}
            for item in (before, incident, latest)
        )
        for key in paragraphs:
            if not any(key in mapping for mapping in (previous, overwritten, current)):
                fields.append(f"{key} 문단은 세 저장본에서 찾지 못했습니다.")
                continue
            fields.extend([
                f"{key} 사고 전: {previous.get(key, '없음')}",
                f"{key} 사고 직후: {overwritten.get(key, '없음')}",
                f"{key} 최신: {current.get(key, '없음')}",
            ])
        return "\n".join([*fields, source_line])
    if state["status"] == "already_restored":
        return f"추가 복구할 문단이 없습니다. 보존할 편집: {preserved_text}.\n{source_line}"
    if state["status"] == "unknown_paragraph":
        return f"세 저장본에서 {', '.join(result['missing_paragraphs'])} 문단을 찾지 못했습니다. 문단 ID를 확인해 주세요.\n{source_line}"
    if state["status"] == "unaffected_paragraph":
        if state["excluded_paragraph_ids"]:
            return f"문단 제외 조건을 적용한 결과 복구할 문단이 없습니다.\n{source_line}"
        return f"요청한 문단은 사고 전과 직후의 비교에서 복구 대상으로 확인되지 않았습니다.\n{source_line}"
    if state["status"] == "review_required":
        keys = ", ".join(result["overlap"])
        reason = f"후속 편집이 겹친 문단 {keys}." if keys else "사고로 문단의 배치 또는 구성이 달라졌습니다."
        before_text = {row["paragraph_id"]: row["text"] for row in before["paragraphs"]}
        latest_text = {row["paragraph_id"]: row["text"] for row in latest["paragraphs"]}
        impact = f"영향 문단: {', '.join(remaining) or '문단 구성'}. {reason}"
        action = "다음 조치: 해당 문단을 함께 편집한 팀원에게 남길 내용을 확인해 주세요."
        details = [
            f"{key} 사고 전: {before_text.get(key, '해당 문단 없음')}\n"
            f"{key} 최신: {latest_text.get(key, '해당 문단 없음')}"
            for key in result["overlap"]
        ]
    else:
        impact = f"영향 문단: {', '.join(remaining)}."
        action = "다음 조치: 미리보기의 복구 내용을 확인한 뒤 승인 또는 거절해 주세요."
        details = [
            f"{row['paragraph_id']} 미리보기: {row['text']}"
            for row in result["preview"] if row["paragraph_id"] in remaining or row["paragraph_id"] in preserved
        ]
    preserve = f"보존할 편집: {preserved_text}."
    if state["emotion"] == "당황":
        action = "다음 조치: " + ("팀원에게 먼저 확인해 주세요." if state["status"] == "review_required" else "미리보기부터 확인해 주세요.")
    if state["emotion"] == "불안":
        preserve += " 최신본에 남는 내용을 먼저 확인해 주세요."
    parts = {"impact": impact, "preserve": preserve, "action": action}
    return "\n".join([*(parts[key] for key in state["style"]), *details, source_line])


def build_graph(server: StdioServerParameters, log: Log):
    def analyze(state: State):
        result = analyze_message(state["message"])
        log.emit("analysis", **result)
        return result

    def document_worker(state: State):
        try:
            articles = search_policy(state["query"], config.DOC_FILE, purpose=state["intent"])
        except (OSError, ValueError) as error:
            log.emit("rag_error", error_type=type(error).__name__)
            return {"articles": [], "status": "policy_unavailable"}
        log.emit("rag_result", articles=articles)
        return {"articles": articles}

    async def system_worker(state: State):
        arguments = {"document_id": state["document_id"]}
        if state["intent"] == "history":
            name = "get_document_history"
        elif state["intent"] == "snapshot":
            name = "get_document_snapshot"
            arguments["version_id"] = state["version_id"]
        else:
            name = "get_document_versions"
            arguments["incident_version_id"] = state["incident_id"]
        try:
            async with stdio_client(server) as (receive, send):
                async with ClientSession(receive, send) as session:
                    connected = await session.initialize()
                    log.emit("mcp_connected", server=connected.serverInfo.name, protocol=connected.protocolVersion)
                    log.emit("mcp_call", tool=name, arguments=arguments)
                    result = await session.call_tool(name, arguments)
        except (OSError, ExceptionGroup) as error:
            log.emit("system_error", error_type=type(error).__name__)
            return {"versions": {"error": "system_unavailable"}}
        versions = result.structuredContent
        if versions is None and len(result.content) == 1 and result.content[0].type == "text":
            try:
                versions = json.loads(result.content[0].text)
            except json.JSONDecodeError:
                pass
        if result.isError or not isinstance(versions, dict):
            versions = {"error": "system_unavailable"}
        log.emit("mcp_result", result=versions)
        return {"versions": versions}

    def judge(state: State):
        if state.get("status") == "cancelled":
            return {"status": "cancelled"}
        if missing_id_fields(state):
            return {"status": "clarification" if state["ambiguous_ids"] else "missing_ids"}
        if state.get("unclear_scope"):
            return {"status": "clarify_scope"}
        if any(len(ids) > 1 for ids in state["version_constraints"].values()):
            return {"status": "clarify_version_context"}
        if state.get("status") == "policy_unavailable":
            return {"status": "policy_unavailable"}
        if state["intent"] == "unsupported":
            return {"status": "no_policy"}
        if state["intent"] == "policy":
            return {"status": "policy_answer" if state["articles"] else "no_policy"}
        if state["intent"] in {"comparison", "recovery"} and not config.REQUIRED_ARTICLES.issubset(
                item["article"] for item in state["articles"]):
            return {"status": "no_policy"}
        versions = state["versions"]
        if "error" in versions:
            error = versions["error"]
            known = {"unknown_document", "unknown_incident", "unknown_version", "invalid_version_chain"}
            return {"status": error if error in known else "system_unavailable"}
        if state["intent"] == "history":
            return {"status": "history_answer"}
        if state["intent"] == "snapshot":
            return {"status": "snapshot_answer"}
        roles = {"before": "사고 전 저장본", "latest": "최신본"}
        for kind, requested in state["version_constraints"].items():
            actual = versions[kind]["version_id"]
            if requested[0] != actual:
                return {
                    "status": "version_context_mismatch",
                    "version_mismatch": f"지정한 {roles[kind]} {requested[0]}와 조회된 {actual}이 다릅니다.",
                }
        selected = state["paragraph_ids"] if state["intent"] == "recovery" else []
        excluded = state.get("excluded_paragraph_ids", [])
        comparison = compare_versions(versions, selected, excluded, include_preview=state["intent"] == "recovery")
        log.emit("comparison", **comparison)
        if state["intent"] == "comparison":
            status = "comparison_answer"
        elif comparison["missing_paragraphs"]:
            status = "unknown_paragraph"
        elif comparison["overlap"] or comparison["structural_change"]:
            status = "review_required"
        elif (selected or excluded) and not comparison["affected"]:
            status = "unaffected_paragraph"
        elif comparison["preview"] is None:
            status = "already_restored"
        else:
            status = "preview_ready"
        return {"comparison": comparison, "status": status}

    def write(state: State):
        reply = render_reply(state)
        log.emit("draft", reply=reply)
        return {"reply": reply}

    def approval(state: State):
        decision = interrupt({"draft": state["reply"], "target": "preview"})
        if decision not in {"approve", "reject"}:
            raise ValueError("승인값은 approve 또는 reject입니다.")
        log.emit("approval", decision=decision)
        return {"status": "approved" if decision == "approve" else "rejected"}

    def clarify(state: State):
        fields = missing_id_fields(state)
        values = {}
        intent = state["intent"]
        constraints = state["version_constraints"].copy()
        targets = state["paragraph_ids"].copy()
        excluded = state.get("excluded_paragraph_ids", []).copy()
        unclear_scope = state.get("unclear_scope", False)
        while fields:
            response = interrupt({"target": "ids", "prompt": id_prompt(fields)})
            if response.casefold() in {"종료", "exit", "quit", "취소"}:
                break
            resolved = resolve_ids(response)
            if intent == "recovery":
                answer_intent = classify_question(response, has_ids=bool(state["document_id"] or resolved["document_id"]))
                if answer_intent in {"comparison", "snapshot"} or read_only_requested(response):
                    if answer_intent not in {"comparison", "snapshot"}:
                        values["status"] = "cancelled"
                        break
                    intent = answer_intent
                    values.update(intent=intent, query=f"{state['query']} {response}")
                    unclear_scope = False
            ids = ["document_id"]
            if intent in {"recovery", "comparison"}:
                ids.append("incident_id")
                constraints.update(version_constraints(response))
            elif intent == "snapshot":
                ids.append("version_id")
                values["latest_snapshot"] = bool(
                    not resolved["version_id"] and requests_latest_snapshot(response)
                ) or state["latest_snapshot"]
            for key in ids:
                candidate = resolved[key]
                if not candidate:
                    continue
                current = values.get(key, state[key])
                correction = _REFERENCE_CORRECTION.search(response) or (
                    key == "incident_id" and version_ids_with_role(normalize("NFKC", response), _INCIDENT_ROLE)
                )
                values[key] = candidate if not current or candidate == current or correction else ""
            fields = missing_id_fields({**state, **values})
            if intent == "recovery":
                scope = paragraph_scope(response)
                supplied = scope["paragraph_ids"]
                if supplied:
                    common = [key for key in targets if key in supplied]
                    unclear_scope |= bool(targets and not common)
                    targets = common if targets else supplied
                excluded.extend(key for key in scope["excluded_paragraph_ids"] if key not in excluded)
                unclear_scope |= scope["unclear_scope"] or bool(set(targets) & set(excluded))
            elif intent in {"snapshot", "comparison"}:
                supplied = extract_ids(response, "P", 2)
                targets.extend(key for key in supplied if key not in targets)
        log.emit("clarification", **values)
        values.update(paragraph_ids=targets, version_constraints=constraints if intent in {"comparison", "recovery"} else {})
        if state["intent"] == "recovery":
            values.update(excluded_paragraph_ids=excluded if intent == "recovery" else [], unclear_scope=unclear_scope)
        return values

    def after_analyze(state: State):
        if missing_id_fields(state):
            return "clarify" if state["interactive"] else "judge"
        return after_clarify(state)

    def after_clarify(state: State):
        if (missing_id_fields(state) or state.get("unclear_scope") or state.get("status") == "cancelled"
                or any(len(ids) > 1 for ids in state["version_constraints"].values())):
            return "judge"
        return "system_worker" if state["intent"] in {"history", "snapshot"} else "document_worker"

    def after_documents(state: State):
        if state["intent"] in {"comparison", "recovery"} and config.REQUIRED_ARTICLES.issubset(
                item["article"] for item in state["articles"]):
            return "system_worker"
        return "judge"

    graph = StateGraph(State)
    for node in (analyze, clarify, document_worker, system_worker, judge, write, approval):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "analyze")
    graph.add_conditional_edges("analyze", after_analyze, ["clarify", "document_worker", "system_worker", "judge"])
    graph.add_conditional_edges("clarify", after_clarify, ["document_worker", "system_worker", "judge"])
    graph.add_conditional_edges("document_worker", after_documents, ["system_worker", "judge"])
    graph.add_edge("system_worker", "judge")
    graph.add_edge("judge", "write")
    graph.add_conditional_edges(
        "write", lambda state: "approval" if state["status"] == "preview_ready" else END, ["approval", END]
    )
    graph.add_edge("approval", END)
    return graph.compile(checkpointer=InMemorySaver())


def read_decision() -> str | None:
    while True:
        try:
            answer = input("미리보기 안내를 승인하시겠습니까? (y: 승인, n: 거절) ").lower().strip()
        except EOFError:
            return None
        if answer in {"y", "n"}:
            return "approve" if answer == "y" else "reject"


def read_input(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except EOFError:
        return None


async def run(args, message: str, *, interactive: bool = False) -> int:
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    output = config.ROOT / "results"
    output.mkdir(exist_ok=True)
    log = Log(output / f"{run_id}.jsonl")
    data = args.data or (config.RESTORED_DATA if args.case == "restored" else config.BASE_DATA)
    log.emit("start", run_id=run_id, case=args.case or ("interactive" if interactive else "custom"),
             data=data.name, message=message)
    server = StdioServerParameters(command=sys.executable, args=[str(config.ROOT / "mcp_server.py"), str(data.resolve())])
    graph = build_graph(server, log)
    cfg = {"configurable": {"thread_id": run_id}}
    state = await graph.ainvoke({"message": message, "interactive": interactive}, cfg)
    displayed = False
    while state.get("__interrupt__"):
        request = state["__interrupt__"][0].value
        if request["target"] == "ids":
            answer = await asyncio.to_thread(read_input, request["prompt"] + " ")
            if answer is None:
                log.emit("finish", status="missing_ids")
                return 0
        else:
            print(f"\n{state['reply']}\n")
            displayed = True
            log.emit("paused", target="preview")
            answer = args.decision or await asyncio.to_thread(read_decision)
            if answer is None:
                log.emit("finish", status="no_decision")
                return 0
        state = await graph.ainvoke(Command(resume=answer), cfg)
    if not displayed:
        print(f"\n{state['reply']}\n")
    log.emit("finish", status=state["status"])
    return int(state["status"] == "system_unavailable")


async def main(args) -> int:
    if args.case or args.message is not None:
        message = args.message if args.message is not None else config.CASES[args.case]
        return await run(args, message)
    result = 0
    while True:
        message = await asyncio.to_thread(read_input, "질문> ")
        if message is None or message.casefold() in {"종료", "exit", "quit"}:
            return result
        if message:
            result = max(result, await run(args, message, interactive=True))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="가상 문서의 문단 복구 미리보기")
    parser.add_argument("--case", choices=config.CASES, help="수업용 예문 실행")
    parser.add_argument("--message", help="한 번 실행할 직접 입력 질문")
    parser.add_argument("--interactive", action="store_true", help="터미널에서 질문을 반복 입력")
    parser.add_argument("--data", type=Path, help="비교할 가상 버전 JSON 파일")
    parser.add_argument("--decision", choices=("approve", "reject"), help="시험용 승인·거절 입력")
    args = parser.parse_args()
    if args.interactive and (args.case or args.message is not None):
        parser.error("--interactive에는 --case 또는 --message를 함께 지정할 수 없습니다.")
    raise SystemExit(asyncio.run(main(args)))
