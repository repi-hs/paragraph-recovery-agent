"""API 키 없이 검증할 수 있는 지침, MCP, 문단 판단과 입력 검증을 시험한다."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import sys
from tempfile import TemporaryDirectory
import unittest

from langchain_core.embeddings import Embeddings
from mcp import StdioServerParameters

import config
from gemini_agents import Analysis
from project import ARTICLE_PATTERN, Log, call_mcp, compare_versions, evidence_text, judge, verify_analysis
from rag_tools import PolicySearch


class CaptureLog:
    def __init__(self):
        self.events = []

    def emit(self, event, **fields):
        self.events.append((event, fields))


class TestEmbeddings(Embeddings):
    """색인과 질의 전달만 시험할 때 사용하는 작은 테스트 벡터."""

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [float(term in text) for term in ("복구", "겹치", "승인", "열람")] + [0.01]


def analysis(**fields):
    return Analysis(
        intent=fields.pop("intent", "recovery"), emotion="중립", uncertain=False,
        evidence="", document_id=fields.pop("document_id", "D001"),
        version_id=fields.pop("version_id", "V002"), use_latest=False,
        expected_before="", expected_latest="", include=fields.pop("include", []),
        exclude=[], unclear_scope=False, **fields,
    ).model_dump()


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def lookup(self, name, args, data=config.BASE_DATA):
        log = CaptureLog()
        server = StdioServerParameters(
            command=sys.executable, args=[str(config.ROOT / "mcp_server.py"), str(data)],
        )
        result = await call_mcp(server, name, args, log)
        self.assertEqual(["mcp_connected", "mcp_call", "mcp_result"], [name for name, _ in log.events])
        return result

    async def versions(self, data=config.BASE_DATA):
        return await self.lookup("get_document_versions", {"document_id": "D001", "incident_version_id": "V002"}, data)

    async def test_partial_preview_preserves_latest_edit(self):
        source = config.BASE_DATA.read_bytes()
        versions = await self.versions()
        diff = compare_versions(versions, [], [], preview=True)
        self.assertEqual(diff["remaining"], ["P02"])
        self.assertEqual(diff["preserve"], ["P03"])
        self.assertEqual(diff["preview"][1]["text"], versions["before"]["paragraphs"][1]["text"])
        self.assertEqual(diff["preview"][2], versions["latest"]["paragraphs"][2])
        self.assertEqual(config.BASE_DATA.read_bytes(), source)

    async def test_brief_display_preserves_evidence(self):
        versions = await self.versions()
        diff = compare_versions(versions, [], [], preview=True)
        articles = await PolicySearch(config.DOC_FILE, TestEmbeddings()).search("복구", include=("1.1", "1.2"))
        facts = {"status": "preview_ready", "comparison": diff, "articles": articles}
        display = StringIO()
        with TemporaryDirectory(dir=config.ROOT) as folder, redirect_stdout(display):
            path = config.ROOT / folder / "run.jsonl"
            log = Log(path, brief=True)
            log.emit("analysis", emotion="불안", evidence="손이 떨려", uncertain=False)
            log.emit("mcp_call", tool="get_document_versions", arguments={"document_id": "D001"})
            log.emit("mcp_result", result=versions)
            log.emit("rag_result", query="복구", articles=articles)
            log.emit("comparison", **diff)
            log.emit("write", reply="응답 전문")
            rows = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        self.assertEqual(rows[2]["result"], versions)
        self.assertEqual(rows[3]["articles"], articles)
        self.assertEqual(rows[-1]["reply"], "응답 전문")
        for value in ("불안", "손이 떨려", "[RAG]", "1.2 후속 편집", "[MCP]", "V003", "후속 편집 P03"):
            self.assertIn(value, display.getvalue())
        self.assertIn(diff["preview"][2]["text"], evidence_text(facts, brief=True))
        self.assertNotIn(articles[0]["text"], evidence_text(facts, brief=True))
        self.assertIn(articles[0]["text"], evidence_text(facts))

    async def test_only_latest_change_blocks_overlapping_recovery(self):
        changed = await self.versions(config.ROOT / "data" / "versions_overlap.json")
        diff = compare_versions(changed, [], [], preview=True)
        self.assertEqual(diff["versions"], {"before": "V001", "incident": "V002", "latest": "V004"})
        self.assertEqual(diff["overlap"], ["P02"])
        self.assertIsNone(diff["preview"])

    async def test_restored_candidate_is_not_written_again(self):
        diff = compare_versions(await self.versions(config.RESTORED_DATA), [], [], preview=True)
        self.assertEqual(diff["restored"], ["P02"])
        self.assertEqual(diff["remaining"], [])
        self.assertIsNone(diff["preview"])

    async def test_unknown_document_and_latest_snapshot(self):
        missing = await self.lookup("get_document_history", {"document_id": "D999"})
        self.assertEqual(missing["error"], "unknown_document")
        snapshot = await self.lookup("get_document_snapshot", {"document_id": "D002", "version_id": ""})
        self.assertEqual(snapshot["version"]["version_id"], "V012")
        self.assertIn("금요일", snapshot["version"]["paragraphs"][-1]["text"])

    async def test_changed_structure_does_not_create_preview(self):
        versions = await self.versions()
        versions = deepcopy(versions)
        versions["incident"]["paragraphs"].pop(1)
        versions["latest"]["paragraphs"].pop(1)
        diff = compare_versions(versions, [], [], preview=True)
        self.assertTrue(diff["structural"])
        self.assertIsNone(diff["preview"])

    async def test_order_change_requires_review_until_original_order_returns(self):
        versions = await self.versions()
        original = versions["before"]["paragraphs"]
        versions["incident"]["paragraphs"] = list(reversed(original))
        versions["latest"]["paragraphs"] = list(reversed(original))
        data = {"system": versions, "articles": [{"article": "1.1"}, {"article": "1.2"}]}
        self.assertEqual(judge(analysis(), data)["status"], "review_required")
        versions["latest"]["paragraphs"] = list(original)
        self.assertEqual(judge(analysis(), data)["status"], "no_recovery_needed")

    async def test_missing_explicit_articles_are_reported(self):
        policies = PolicySearch(config.DOC_FILE, TestEmbeddings())
        for requested, status in [(("2.1", "9.9"), "partial_policy"), (("9.9",), "no_policy")]:
            rows = await policies.search("규정 조회", exact=requested)
            facts = judge(analysis(intent="policy"), {
                "system": None, "searched": True, "articles": rows, "requested_articles": requested,
            })
            self.assertEqual(facts["status"], status)
            self.assertEqual(facts["missing_articles"], ["9.9"])

    async def test_korean_article_notation_preserves_missing_numbers(self):
        policies = PolicySearch(config.DOC_FILE, TestEmbeddings())
        for question in (
            "복구 지침 2.1과 제9.9조의 내용을 각각 알려 주세요.",
            "복구 지침 제2.1조와 제9.9조를 알려 주세요.",
            "확인할 조항은 제 2.1 조, 9.9.",
        ):
            with self.subTest(question=question):
                requested = tuple(ARTICLE_PATTERN.findall(question))
                self.assertEqual(requested, ("2.1", "9.9"))
                rows = await policies.search(question, exact=requested)
                facts = judge(analysis(intent="policy"), {
                    "system": None, "searched": True, "articles": rows, "requested_articles": requested,
                })
                self.assertEqual(facts["status"], "partial_policy")
                self.assertEqual(facts["missing_articles"], ["9.9"])

    def test_article_boundaries(self):
        self.assertEqual(ARTICLE_PATTERN.findall("복구 지침 제9.9조."), ["9.9"])
        self.assertEqual(ARTICLE_PATTERN.findall("지침 9.9."), ["9.9"])
        self.assertEqual(ARTICLE_PATTERN.findall("2.1.3, 2026.12.11, v2.1"), [])

    def test_uncertain_emotion_does_not_assert_a_feeling(self):
        for uncertain, evidence in ((True, "걱정"), (False, "사용자가 말하지 않은 감정")):
            raw = {**analysis(), "emotion": "불안", "uncertain": uncertain, "evidence": evidence}
            parsed, pending = verify_analysis(raw, [config.CASES["uncertain"]])
            self.assertEqual(pending, "")
            self.assertTrue(parsed["uncertain"])
            self.assertEqual(parsed["style"], config.UNCERTAIN_STYLE)

    async def test_real_document_lookup_and_vector_retrieval(self):
        policies = PolicySearch(config.DOC_FILE, TestEmbeddings())
        clauses = await policies.search("미리보기 승인", exact=("2.1", "9.9"))
        self.assertEqual([row["article"] for row in clauses], ["2.1"])
        self.assertIn("읽기 전용", clauses[0]["text"])
        ranked = await policies.search("잘못 덮어쓴 문단 복구 겹치")
        self.assertTrue(any(row["method"] == "벡터 검색" for row in ranked))
        self.assertTrue(all(row["source"] == config.DOC_FILE.name for row in ranked))

    def test_model_cannot_invent_missing_id_or_drop_explicit_scope(self):
        parsed, question = verify_analysis(analysis(), ["D001 문단을 복구해 주세요."])
        self.assertEqual(parsed["version_id"], "")
        self.assertIn("사고 직후", question)
        _, question = verify_analysis(analysis(), ["D1 V2에서 P02만 복구해 주세요."])
        self.assertIn("범위", question)

    def test_id_normalization_accepts_user_short_forms(self):
        parsed, question = verify_analysis(
            analysis(document_id="D002", version_id="V011", include=["P12"]),
            ["D2 v-11에서 p12를 복구해 주세요."],
        )
        self.assertEqual((parsed["document_id"], parsed["version_id"], parsed["include"]), ("D002", "V011", ["P12"]))
        self.assertEqual(question, "")

    async def test_missing_policy_blocks_preview_and_comparison_is_read_only(self):
        versions = await self.versions()
        evidence = {"articles": [], "system": versions, "searched": True}
        self.assertEqual(judge(analysis(), evidence)["status"], "missing_evidence")
        evidence["articles"] = [{"article": "1.1"}, {"article": "1.2"}]
        facts = judge(analysis(intent="comparison"), evidence)
        self.assertEqual(facts["status"], "comparison_answer")
        self.assertIsNone(facts["comparison"]["preview"])


if __name__ == "__main__":
    unittest.main()
