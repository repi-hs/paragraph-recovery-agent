import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
NEUTRAL_QUESTION = "협업 문서 D001 V002 문단을 잘못 덮어썼어요. 부분 복구 범위와 편집 겹침 기준을 알려 주세요."
COMPARISON_KEYS = ("affected", "later_edits", "restored", "overlap", "preview")


def invoke_cli(*arguments, user_input=""):
    completed = subprocess.run(
        [sys.executable, "project.py", *arguments],
        cwd=ROOT,
        input=user_input,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        timeout=40,
        check=False,
    )
    outcome = f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    if completed.returncode != 0:
        raise AssertionError(f"CLI exited with {completed.returncode}\n{outcome}")
    return completed.stdout


def load_trace(stdout_start):
    log_path = RESULTS / f"{stdout_start['run_id']}.jsonl"
    if not log_path.is_file():
        raise AssertionError(f"Missing run log {log_path}")
    trace = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    if not trace or trace[0] != stdout_start or trace[-1]["event"] != "finish":
        raise AssertionError(f"Incomplete trace in {log_path}")
    return trace


def run_case(*arguments, decision_input=None):
    stdout = invoke_cli(*arguments, user_input=decision_input or "")
    try:
        stdout_start = json.loads(stdout.partition("\n")[0])
    except json.JSONDecodeError as error:
        raise AssertionError(f"CLI did not print a run ID\n{stdout}") from error
    return stdout, load_trace(stdout_start)


def run_dialogue(dialogue, *arguments):
    stdout = invoke_cli(*arguments, user_input=dialogue)
    traces = []
    decoder = json.JSONDecoder()
    for line in stdout.splitlines():
        start = line.find('{"event"')
        if start >= 0:
            entry, _ = decoder.raw_decode(line, start)
            if entry["event"] == "start":
                traces.append(load_trace(entry))
    return stdout, traces


def event(trace, name):
    matches = [entry for entry in trace if entry["event"] == name]
    if len(matches) != 1:
        raise AssertionError(f"Expected one {name} event, found {len(matches)}")
    return matches[0]


class RecoveryAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_files = {
            path: path.read_bytes() for path in (ROOT / "data").glob("*.json")
        }
        if not cls.fixture_files:
            raise AssertionError("No document version fixtures found")
        cls.neutral_stdout, cls.neutral_trace = run_case("--case", "neutral", decision_input="y\n")

    @classmethod
    def tearDownClass(cls):
        after = {path: path.read_bytes() for path in (ROOT / "data").glob("*.json")}
        if after != cls.fixture_files:
            raise AssertionError("A source JSON fixture changed during execution")

    def assert_status(self, trace, expected):
        self.assertEqual(event(trace, "finish")["status"], expected)

    def articles(self, trace):
        return [item["article"] for item in event(trace, "rag_result")["articles"]]

    def assert_no_events(self, trace, *names):
        recorded = {entry["event"] for entry in trace}
        self.assertEqual(recorded.intersection(names), set())

    def test_partial_recovery_and_interactive_approval(self):
        trace = self.neutral_trace
        self.assert_status(trace, "approved")
        self.assertTrue(self.articles(trace))
        comparison = event(trace, "comparison")
        self.assertEqual(comparison["affected"], ["P02"])
        self.assertEqual(comparison["later_edits"], ["P03"])
        self.assertEqual(comparison["overlap"], [])
        self.assertIsInstance(comparison["preview"], list)
        preview = {paragraph["paragraph_id"]: paragraph["text"] for paragraph in comparison["preview"]}
        self.assertEqual(preview["P02"], "설문 응답 24명 중 18명이 공동 편집 기능을 이용했다.")
        self.assertEqual(preview["P03"], "공동 편집 기능 이용 조사 설문지. 팀 검토본, 2026.")
        self.assertIn(event(trace, "draft")["reply"].strip(), self.neutral_stdout)

        steps = [entry["event"] for entry in trace]
        self.assertLess(steps.index("draft"), steps.index("paused"))
        self.assertLess(steps.index("paused"), steps.index("approval"))
        self.assertLess(steps.index("approval"), steps.index("finish"))

        dialogue = "D1 V2에서 P02만 다시 돌려놔 줄래? 참고문헌은 그대로 둬.\ny\n종료\n"
        _, traces = run_dialogue(dialogue)
        self.assertEqual(len(traces), 1)
        self.assert_status(traces[0], "approved")
        self.assertEqual(event(traces[0], "comparison")["preview"], comparison["preview"])

    def test_latest_version_alone_changes_recovery_outcome(self):
        baseline = event(self.neutral_trace, "mcp_result")["result"]
        _, trace = run_case("--case", "neutral", "--data", "data/versions_overlap.json")
        self.assertEqual(event(self.neutral_trace, "start")["message"], event(trace, "start")["message"])
        changed = event(trace, "mcp_result")["result"]
        self.assertEqual(baseline["before"], changed["before"])
        self.assertEqual(baseline["incident"], changed["incident"])
        self.assertNotEqual(baseline["latest"], changed["latest"])
        overlap = event(trace, "comparison")
        self.assertEqual(overlap["affected"], ["P02"])
        self.assertEqual(overlap["overlap"], ["P02"])
        self.assertIsNone(overlap["preview"])
        self.assertNotIn("paused", [entry["event"] for entry in trace])
        self.assert_status(trace, "review_required")

    def test_emotional_context_changes_reply_without_changing_evidence(self):
        baseline = self.neutral_trace
        self.assertEqual(event(baseline, "analysis")["emotion"], "중립")
        neutral_reply = event(baseline, "draft")["reply"]
        self.assertTrue(neutral_reply.splitlines()[0].startswith("영향 문단"))
        replies = {neutral_reply}
        cases = (("flustered", "당황", "영향 문단"), ("anxious", "불안", "보존할 편집"))
        for scenario, emotion, opening in cases:
            with self.subTest(emotion=emotion):
                stdout, trace = run_case("--case", scenario, "--decision", "approve")
                self.assertTrue(event(trace, "start")["message"].startswith(NEUTRAL_QUESTION + " "))
                self.assertEqual(event(trace, "analysis")["emotion"], emotion)
                self.assertEqual(event(baseline, "analysis")["query"], event(trace, "analysis")["query"])
                self.assertEqual(self.articles(baseline), self.articles(trace))
                self.assertEqual(
                    event(baseline, "mcp_result")["result"], event(trace, "mcp_result")["result"]
                )
                before = event(baseline, "comparison")
                after = event(trace, "comparison")
                for key in COMPARISON_KEYS:
                    self.assertEqual(before[key], after[key], key)
                reply = event(trace, "draft")["reply"]
                self.assertNotIn(reply, replies)
                self.assertTrue(reply.splitlines()[0].startswith(opening))
                if scenario == "flustered":
                    self.assertLess(len(reply), len(neutral_reply))
                self.assertIn(reply.strip(), stdout)
                self.assert_status(trace, "approved")
                replies.add(reply)

    def test_rejection_is_recorded_after_pause(self):
        _, trace = run_case("--case", "neutral", "--decision", "reject")
        self.assert_status(trace, "rejected")
        steps = [entry["event"] for entry in trace]
        self.assertLess(steps.index("paused"), steps.index("approval"))

    def test_missing_document_is_handled(self):
        _, trace = run_case("--case", "missing")
        self.assertTrue(event(trace, "mcp_result")["result"]["error"])
        self.assert_status(trace, "unknown_document")

    def test_missing_incident_version_is_handled(self):
        question = NEUTRAL_QUESTION.replace("V002", "V999")
        _, trace = run_case("--case", "neutral", "--message", question)
        self.assertTrue(event(trace, "mcp_result")["result"]["error"])
        self.assert_status(trace, "unknown_incident")

    def test_request_without_ids_is_handled(self):
        _, trace = run_case("--case", "neutral", "--message", "잘못 덮어쓴 문단을 부분 복구해 주세요.")
        self.assert_status(trace, "missing_ids")

    def test_unrelated_question_has_no_applicable_policy(self):
        _, trace = run_case("--case", "unknown")
        self.assertFalse(self.articles(trace))
        self.assert_status(trace, "no_policy")

    def test_already_restored_paragraph_needs_no_preview(self):
        _, trace = run_case("--case", "restored")
        comparison = event(trace, "comparison")
        self.assertIn("P02", comparison["restored"])
        self.assertIsNone(comparison["preview"])
        self.assert_status(trace, "already_restored")

    def test_interactive_follows_up_for_ids_and_accepts_rejection(self):
        question = "문단을 잘못 덮어썼어. 되살리고 싶어."
        stdout, traces = run_dialogue(f"{question}\nD2\nV11\nn\n종료\n")
        self.assertTrue(stdout.startswith("질문> "))
        self.assertIn("문서 ID", stdout)
        self.assertIn("사고 직후 버전 ID를 하나", stdout)
        completed = [trace for trace in traces if event(trace, "finish")["status"] == "rejected"]
        self.assertEqual(len(completed), 1)
        trace = completed[0]
        versions = event(trace, "mcp_result")["result"]
        self.assertEqual(versions["document_id"], "D002")
        self.assertEqual(
            [versions[key]["version_id"] for key in ("before", "incident", "latest")],
            ["V010", "V011", "V012"],
        )
        comparison = event(trace, "comparison")
        self.assertEqual(comparison["affected"], ["P12"])
        self.assertEqual(comparison["later_edits"], ["P13"])
        self.assertIsInstance(comparison["preview"], list)
        self.assertEqual(event(trace, "approval")["decision"], "reject")

    def test_flexible_ids_in_read_only_comparison(self):
        question = "d-001 문서 v 002에서 뭐가 바뀌었어?"
        stdout, trace = run_case("--message", question)
        self.assert_status(trace, "comparison_answer")
        versions = event(trace, "mcp_result")["result"]
        self.assertEqual(versions["document_id"], "D001")
        self.assertEqual(
            [versions[key]["version_id"] for key in ("before", "incident", "latest")],
            ["V001", "V002", "V003"],
        )
        self.assertEqual(event(trace, "comparison")["affected"], ["P02"])
        self.assertIn("P02", event(trace, "draft")["reply"])
        self.assertIn(event(trace, "draft")["reply"].strip(), stdout)
        self.assertFalse({"paused", "approval"} & {entry["event"] for entry in trace})

    def test_interactive_retains_comparison_when_only_version_id_was_missing(self):
        _, traces = run_dialogue("D002 문서에서 뭐가 바뀌었어?\nV11\n종료\n")
        completed = [trace for trace in traces if event(trace, "finish")["status"] == "comparison_answer"]
        self.assertEqual(len(completed), 1)
        trace = completed[0]
        call = event(trace, "mcp_call")
        self.assertEqual(call["arguments"], {"document_id": "D002", "incident_version_id": "V011"})
        self.assertEqual(event(trace, "comparison")["affected"], ["P12"])
        self.assertNotIn("paused", {entry["event"] for entry in trace})

    def test_interactive_answers_policy_history_and_unrelated_questions(self):
        questions = "승인하면 원본도 바뀌어?\n프린터 연결\nD001 최신 버전 뭐야?\nD2 발표 준비 자료의 최근 저장본은 몇 버전이야?\n"
        stdout, traces = run_dialogue(questions, "--interactive")
        statuses = [event(trace, "finish")["status"] for trace in traces]
        self.assertEqual(statuses, ["policy_answer", "no_policy", "history_answer", "history_answer"])
        policy, unrelated, history, recent = traces
        self.assertIn("2.1", self.articles(policy))
        self.assertIn("검토 상태", event(policy, "draft")["reply"])
        self.assertIn("원본", event(policy, "draft")["reply"])
        self.assertNotIn("mcp_call", {entry["event"] for entry in policy})
        self.assertNotIn("문서 ID를", event(unrelated, "draft")["reply"])
        self.assertEqual(event(history, "mcp_call")["tool"], "get_document_history")
        self.assertEqual(event(history, "mcp_result")["result"]["latest_version_id"], "V003")
        self.assertIn("V003", event(history, "draft")["reply"])
        self.assertEqual(event(recent, "mcp_call")["tool"], "get_document_history")
        self.assertEqual(event(recent, "mcp_result")["result"]["latest_version_id"], "V012")
        self.assertTrue(stdout.rstrip().endswith("질문>"))

    def test_multiple_document_ids_request_clarification(self):
        question = "D001과 D002 문서 V002에서 뭐가 바뀌었어?"
        stdout, traces = run_dialogue(f"{question}\nD001\n종료\n")
        self.assertEqual(len(traces), 1)
        trace = traces[0]
        self.assert_status(trace, "comparison_answer")
        self.assertIn("문서 ID를 하나", stdout)
        self.assertEqual(event(trace, "clarification")["document_id"], "D001")
        steps = [entry["event"] for entry in trace]
        self.assertLess(steps.index("clarification"), steps.index("mcp_call"))

    def test_recovery_targets_only_the_requested_paragraph(self):
        cases = (("P03", "unaffected_paragraph"), ("P99", "unknown_paragraph"))
        for paragraph, status in cases:
            with self.subTest(paragraph=paragraph):
                _, trace = run_case("--message", f"D001 V002의 {paragraph} 문단을 복구해 줘.")
                self.assert_status(trace, status)
                self.assertIsNone(event(trace, "comparison")["preview"])
                self.assertFalse({"paused", "approval"} & {entry["event"] for entry in trace})

    def test_request_to_skip_recovery_compares_changes_without_approval(self):
        question = "D001 V002에서 문단을 잘못 덮어썼어. 복구는 하지 말고 바뀐 곳만 알려줘."
        _, trace = run_case("--message", question)
        self.assert_status(trace, "comparison_answer")
        comparison = event(trace, "comparison")
        self.assertEqual(comparison["affected"], ["P02"])
        self.assertIsNone(comparison["preview"])
        self.assertIn("P02", event(trace, "draft")["reply"])
        self.assert_no_events(trace, "paused", "approval")

    def test_excluding_the_only_affected_paragraph_leaves_no_recovery_preview(self):
        question = "D001 V002에서 P02는 빼고 나머지 문단만 복구해줘."
        _, trace = run_case("--message", question)
        self.assert_status(trace, "unaffected_paragraph")
        self.assertIsNone(event(trace, "comparison")["preview"])
        self.assert_no_events(trace, "paused", "approval")

    def test_unknown_three_digit_paragraph_does_not_expand_recovery_scope(self):
        question = "D001 V002의 P100 문단만 복구해줘."
        _, trace = run_case("--message", question)
        self.assert_status(trace, "unknown_paragraph")
        comparison = event(trace, "comparison")
        self.assertEqual(comparison["missing_paragraphs"], ["P100"])
        self.assertIsNone(comparison["preview"])
        self.assertIn("P100", event(trace, "draft")["reply"])
        self.assert_no_events(trace, "paused", "approval")

    def test_explicit_policy_clause_returns_only_requested_clause(self):
        question = "복구 지침 1.2에는 뭐라고 쓰여 있어?"
        _, trace = run_case("--message", question)
        self.assert_status(trace, "policy_answer")
        self.assertEqual(self.articles(trace), ["1.2"])
        self.assertIn("근거: recovery_policy.txt 1.2", event(trace, "draft")["reply"])
        self.assert_no_events(trace, "mcp_call", "paused", "approval")

    def test_document_list_wording_queries_actual_mcp_catalog(self):
        _, trace = run_case("--message", "문서 리스트 보여줘.")
        self.assert_status(trace, "history_answer")
        call = event(trace, "mcp_call")
        self.assertEqual(call["tool"], "get_document_history")
        self.assertEqual(call["arguments"], {"document_id": ""})
        documents = event(trace, "mcp_result")["result"]["documents"]
        self.assertEqual([document["document_id"] for document in documents], ["D001", "D002"])
        self.assert_no_events(trace, "paused", "approval")

    def test_two_explicit_accident_versions_require_clarification(self):
        question = "D001 문서에서 사고 직후 V002 또는 사고 직후 V003은 뭐가 바뀌었어?"
        _, trace = run_case("--message", question)
        self.assert_status(trace, "clarification")
        self.assertIn("사고 직후 버전 ID", event(trace, "draft")["reply"])
        self.assert_no_events(trace, "mcp_call", "paused", "approval")

    def test_historical_paragraph_reads_the_named_saved_version(self):
        _, trace = run_case("--message", "D001 V001의 P02 내용이 뭐야?")
        self.assert_status(trace, "snapshot_answer")
        call = event(trace, "mcp_call")
        self.assertEqual(call["tool"], "get_document_snapshot")
        self.assertEqual(call["arguments"], {"document_id": "D001", "version_id": "V001"})
        version = event(trace, "mcp_result")["result"]["version"]
        self.assertEqual(version["version_id"], "V001")
        expected_text = "설문 응답 24명 중 18명이 공동 편집 기능을 이용했다."
        self.assertIn({"paragraph_id": "P02", "text": expected_text}, version["paragraphs"])
        self.assertIn(expected_text, event(trace, "draft")["reply"])
        self.assert_no_events(trace, "paused", "approval")

    def test_anxiety_expression_preserves_document_version_and_target_paragraph(self):
        question = "D001 V002 P02가 지워질까 봐 불안해요. 그 부분만 복구해 주세요."
        _, trace = run_case("--message", question, decision_input="n\n")
        self.assert_status(trace, "rejected")
        analysis = event(trace, "analysis")
        self.assertEqual(analysis["emotion"], "불안")
        self.assertEqual(analysis["paragraph_ids"], ["P02"])
        self.assertEqual(
            event(trace, "mcp_call")["arguments"],
            {"document_id": "D001", "incident_version_id": "V002"},
        )
        self.assertEqual(event(trace, "comparison")["affected"], ["P02"])
        self.assertIn("P02 미리보기", event(trace, "draft")["reply"])
        self.assertEqual(event(trace, "paused")["target"], "preview")
        self.assertEqual(event(trace, "approval")["decision"], "reject")

        question = "팀원 수정까지 잃을까 봐 걱정돼. D001 V002에서 P02를 편집 전 문장으로 바꿔 줄래?"
        _, trace = run_case("--message", question, decision_input="n\n")
        self.assert_status(trace, "rejected")
        self.assertEqual(event(trace, "analysis")["emotion"], "불안")
        self.assertEqual(event(trace, "comparison")["affected"], ["P02"])

    def test_credit_card_approval_question_is_outside_document_policy(self):
        _, trace = run_case("--message", "승인 실패한 신용카드 이유가 뭐야?")
        self.assert_status(trace, "no_policy")
        self.assertFalse(self.articles(trace))
        self.assert_no_events(trace, "mcp_call", "paused", "approval")


    def test_deferred_recovery_and_selected_subset_do_not_request_approval(self):
        cases = (
            ("D001 사고 직후 V002입니다. 복구는 보류해 주세요. 바뀐 문단이 무엇인지 먼저 알려줘.", "comparison_answer"),
            ("D001 V002 문단 잘못 덮어썼는데 미리보기는 필요 없어요.", "no_policy"),
            ("D001 V002에서 P02는 일단 그대로 두고 나머지를 복구해 주세요.", "unaffected_paragraph"),
            ("D001 V002 P02랑 P03 중 P03만 복구해줘.", "unaffected_paragraph"),
            ("D001 V002에서 P02를 돌려놓지는 말고 변경 사항을 보여줘.", "comparison_answer"),
            ("D001 V002에서 P02는 돌려놓지 말고 나머지 문단을 복구해 줘.", "unaffected_paragraph"),
            ("D2 V11에서 P12는 돌려놔 주지 말고 P13만 복구해 줘.", "unaffected_paragraph"),
            ("D2 V11에서 P12는 사고 전 상태로 바꾸지 말고 나머지만 복원해 줘.", "unaffected_paragraph"),
        )
        for question, status in cases:
            with self.subTest(question=question):
                _, trace = run_case("--message", question)
                self.assert_status(trace, status)
                self.assertFalse({"paused", "approval"} & {row["event"] for row in trace})

    def test_named_reference_roles_cannot_silently_change(self):
        _, trace = run_case("--message", "D001 최신본 V003입니다. 문단 복구해 줘.")
        self.assert_status(trace, "missing_ids")
        self.assertNotIn("mcp_call", {row["event"] for row in trace})

        _, trace = run_case("--message", "D001 사고 직후 V002, 최신본은 V999입니다. 문단 복구해 줘.")
        self.assert_status(trace, "version_context_mismatch")
        self.assertIn("V999", event(trace, "draft")["reply"])
        self.assertIn("V003", event(trace, "draft")["reply"])
        self.assertFalse({"paused", "approval"} & {row["event"] for row in trace})

    def test_clarifying_answer_can_change_version_or_remove_recovery(self):
        dialogue = ("사고 직후 V002에 문단을 잘못 덮어써서 복구하고 싶어요.\n"
                    "D001이에요. 그리고 사고 직후 버전은 V003으로 정정합니다.\nn\n종료\n")
        _, traces = run_dialogue(dialogue)
        self.assertEqual(len(traces), 1)
        self.assert_status(traces[0], "rejected")
        self.assertEqual(event(traces[0], "mcp_call")["arguments"]["incident_version_id"], "V003")

        dialogue = ("문단을 잘못 덮어썼어. 되살리고 싶어.\n"
                    "D001 V002야. 그런데 복구는 하지 말고 차이만 알려 주세요.\n종료\n")
        _, traces = run_dialogue(dialogue)
        self.assertEqual(len(traces), 1)
        self.assert_status(traces[0], "comparison_answer")
        self.assertIsNone(event(traces[0], "comparison")["preview"])
        self.assertFalse({"paused", "approval"} & {row["event"] for row in traces[0]})


if __name__ == "__main__":
    unittest.main()
