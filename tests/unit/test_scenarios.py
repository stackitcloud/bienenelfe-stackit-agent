import copy, importlib.util, io, json, os, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import yaml

BASE = Path(__file__).resolve().parents[2] / "evaluation"
sys.path.insert(0, str(BASE))
from scenarios import check_turn, reference_case
import run as runner

CASES = yaml.safe_load((BASE / "cases.yaml").read_text())
MULTI = next(c for c in CASES["cases"] if c["id"] == "conversation-lza-to-cli-vm")
FRESH = next(c for c in CASES["cases"] if c["id"] == "cli-vm-empty-project-fresh")
COMMANDS = """stackit --project-id "$PROJECT_ID" network create --name demo
stackit --project-id "$PROJECT_ID" server create --name demo --machine-type g2i.1 --network-id "$NETWORK_ID" --boot-volume-source-id "$IMAGE_ID" --boot-volume-source-type image --boot-volume-size 64
"""


def trace(question):
    return {"question": question, "plan": {"code": False}}


class Tests(unittest.TestCase):
    def test_empty_project_minimum_accepts_network_id_without_separate_nic(self):
        report = check_turn(FRESH, 0, COMMANDS, trace(FRESH["messages"][0]["content"]))
        self.assertTrue(report["minimum_checks_passed"], report["failed_checks"])
        self.assertIsNone(report["checks"]["not_repeating_previous_answer"])

    def test_short_project_flag_is_accepted(self):
        report = check_turn(
            FRESH, 0, COMMANDS.replace("--project-id", "-p"), trace(FRESH["messages"][0]["content"])
        )
        self.assertTrue(report["minimum_checks_passed"], report["failed_checks"])

    def test_server_create_alone_does_not_pass(self):
        report = check_turn(
            FRESH, 0, COMMANDS.splitlines()[1], trace(FRESH["messages"][0]["content"])
        )
        self.assertFalse(report["minimum_checks_passed"])
        self.assertIn("network_created", report["failed_checks"])

    def test_existing_nic_syntax_is_an_accepted_alternative(self):
        report = check_turn(
            FRESH,
            0,
            COMMANDS.replace("--network-id", "--network-interface-ids"),
            trace(FRESH["messages"][0]["content"]),
        )
        self.assertTrue(report["minimum_checks_passed"], report["failed_checks"])

    def test_repeat_is_detected_even_if_citation_footer_changes(self):
        report = check_turn(
            MULTI,
            1,
            "Platform services list\nGelesene Quellen:\nnew",
            trace(MULTI["messages"][1]["content"]),
            previous="Platform services list\nGelesene Quellen:\nold",
        )
        self.assertFalse(report["checks"]["not_repeating_previous_answer"])

    def test_new_topic_requires_current_question_and_no_terraform_substitution(self):
        report = check_turn(
            MULTI, 1, COMMANDS, trace("Liste Platform Services"), previous="Platform list"
        )
        self.assertFalse(report["minimum_checks_passed"])
        self.assertTrue(any("question" in f for f in report["failed_checks"]))

    def test_missing_planner_trace_is_unknown_not_an_observed_failure(self):
        report = check_turn(FRESH, 0, COMMANDS, {})
        self.assertIsNone(report["checks"]["planner_output_type"])
        self.assertIsNone(report["checks"]["latest_question_keeps_cli"])
        self.assertTrue(report["minimum_checks_passed"])

    def test_source_expectations_switch_with_the_current_turn(self):
        self.assertEqual(
            reference_case(MULTI, 0)["reference_sources"],
            ["https://github.com/stackitcloud/stackit-landing-zone"],
        )
        self.assertEqual(
            reference_case(MULTI, 1)["reference_sources"],
            ["https://github.com/stackitcloud/stackit-cli"],
        )
        self.assertEqual(len(MULTI["reference_sources"]), 2)

    def test_no_existing_scenario_changes_other_tests(self):
        self.assertIsNone(check_turn({"messages": []}, 0, "text", {}))

    def invoke(self, side_effect):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        catalog = {"schema_version": 1, "cases": [MULTI, FRESH]}
        (root / "cases.yaml").write_text(yaml.safe_dump(catalog))
        (root / "backends.yaml").write_text(
            yaml.safe_dump(
                {
                    "backends": {
                        "assistant": {
                            "kind": "assistant",
                            "base_url": "http://test.invalid/v1",
                            "model": "test",
                            "parameters": {},
                        }
                    }
                }
            )
        )
        args = [
            "run.py",
            "--cases",
            str(root / "cases.yaml"),
            "--backends",
            str(root / "backends.yaml"),
            "--output",
            str(root / "result.jsonl"),
            "--mode",
            "end-to-end",
            "--limit",
            "2",
        ]
        with (
            patch.object(sys, "argv", args),
            patch.object(runner, "api", side_effect=side_effect),
            redirect_stdout(io.StringIO()),
        ):
            runner.main()
        return [json.loads(s) for s in (root / "result.jsonl").read_text().splitlines()]

    def test_runner_preserves_real_previous_answer_and_keeps_fresh_chat_empty(self):
        calls = []

        def api(url, body, key):
            calls.append(copy.deepcopy(body))
            return {
                "choices": [{"message": {"content": "Generated answer " + str(len(calls))}}],
                "research_trace": trace(body["messages"][-1]["content"]),
            }

        rows = self.invoke(api)
        self.assertEqual(len(calls), 3)
        self.assertEqual(
            calls[1]["messages"][1], {"role": "assistant", "content": "Generated answer 1"}
        )
        self.assertEqual(len(calls[2]["messages"]), 1)
        self.assertNotIn("turn_checks", json.dumps(calls))
        self.assertNotIn("rubric", json.dumps(calls))
        self.assertEqual(len(rows[1]["turn_diagnostics"]), 2)

    def test_failed_followup_retains_first_turn_for_diagnosis(self):
        count = 0

        def api(url, body, key):
            nonlocal count
            count += 1
            if count == 2:
                raise TimeoutError("simulated")
            return {
                "choices": [{"message": {"content": "Generated answer"}}],
                "research_trace": trace(body["messages"][-1]["content"]),
            }

        rows = self.invoke(api)
        self.assertEqual(rows[1]["error"], "TimeoutError")
        self.assertEqual(len(rows[1]["turns"]), 1)
        self.assertEqual(len(rows[1]["turn_diagnostics"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
