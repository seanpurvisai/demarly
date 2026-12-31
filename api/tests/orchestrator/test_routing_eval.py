import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals.routing.score import is_correct, is_wrong_agent, load_cases, render

API = Path(__file__).resolve().parents[2]
EVAL = API / "evals" / "routing"


@pytest.mark.parametrize(
    ("predicted", "correct", "wrong_agent"),
    [
        ({"agents": [" DESIGN ", "Research"]}, True, False),
        ({"agent": "research"}, False, False),
        ({"agents": ["research", "ops"]}, False, True),
        ({"agents": ["research", "design", "ops"]}, False, True),
        ({"agents": ["research", "design", "RESEARCH"]}, False, True),
    ],
)
def test_exact_recipient_scoring(predicted, correct, wrong_agent):
    expected = {"action": "delegate", "agents": ["research", "design"], "acceptable_agents": ["ops"]}
    row = {"action": "delegate", **predicted}
    assert is_correct(row, expected) is correct
    assert is_wrong_agent(row, expected) is wrong_agent


def test_single_recipient_alternatives_and_backup_clarify():
    gold = {"action": "delegate", "agent": "research", "acceptable_agents": ["design"]}
    assert is_correct({"action": "delegate", "agent": "DESIGN"}, gold)
    both = {"action": "delegate", "agents": ["research", "design"]}
    assert not is_correct(both, gold)
    assert is_wrong_agent(both, gold)
    assert is_correct({"action": "delegate", "agent": "research"}, {"action": "delegate", "agents": ["research"]})
    backup = {"action": "clarify", "acceptable_agents": ["design"]}
    assert is_correct({"action": "clarify", "agent": None}, backup)
    assert is_correct({"action": "delegate", "agent": "design"}, backup)
    assert not is_correct(None, backup)


def test_recipient_error_rates_are_separate_from_missing_rows():
    expected = {"action": "delegate", "agents": ["research", "design"]}
    cases = [{"id": name, "expected": expected} for name in ("partial", "extra", "absent")]
    preds = {
        "partial": {"action": "delegate", "agent": "design"},
        "extra": {"action": "delegate", "agents": ["research", "design", "ops"]},
    }
    report, missing, accuracy, wrong_rate = render(cases, preds)
    assert missing == 1
    assert accuracy == 0
    assert wrong_rate == pytest.approx(1 / 3)
    assert "missing_recipient_rate\t0.667\t2/3" in report
    assert "extra_recipient_rate\t0.333\t1/3" in report


def test_runner_reports_group_recipients(tmp_path):
    cases = load_cases(EVAL / "cases.groups.jsonl")
    cases = [case for case in cases if "exclusion" not in case["tags"]]
    case_file = tmp_path / "cases.jsonl"
    case_file.write_text("".join(json.dumps(case) + "\n" for case in cases), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(EVAL / "run_router.py"), "--cases", str(case_file)],
        cwd=API,
        check=True,
        capture_output=True,
        text=True,
    )
    preds = {row["id"]: row for row in map(json.loads, result.stdout.splitlines())}
    for case in cases:
        row = preds[case["id"]]
        assert row["agent"] is None
        assert sorted(row["agents"]) == sorted(case["expected"]["agents"])
        assert row["action"] == "delegate"
