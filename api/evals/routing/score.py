"""Score router predictions against api/evals/routing/cases.jsonl.

A prediction is correct when:

- the action matches the gold action, and
- if that action is delegate, the agent is the gold agent or is listed in
  acceptable_agents for single-recipient cases, or the predicted names match
  the complete expected agents list (order does not matter, duplicates fail).

A singular agent prediction represents a list of one recipient.

Gold clarify with a non-empty acceptable_agents also counts a delegate to one
of those agents as correct. That is how an offline specialist with a real
backup is marked: asking the user is right, and so is the backup. Ambiguous
and no-fit rows leave acceptable_agents empty, so a guess there is wrong.

wrong-agent: invalid delegation or a delegation with extra recipients.
over-clarify: predicted clarify when the gold action is delegate or answer.

Usage:
    python score.py predictions.jsonl [--cases cases.jsonl]
    python score.py predictions.jsonl --min-accuracy 0.8 --max-wrong-agent 0.05

Exit 2 if a gold id has no prediction or a file is unreadable.
Exit 1 if a threshold fails. Exit 0 when every gate that was set passes.
Missing predictions count against accuracy.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTIONS = ("delegate", "answer", "clarify")


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    # PowerShell 5 `>` writes UTF-16 LE, sometimes without a clean sample.
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16")
    return raw.decode("utf-8")


def load_cases(path: Path) -> list[dict]:
    cases = []
    seen: set[str] = set()
    for line_no, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{line_no}: {exc}") from exc
        case_id = row.get("id")
        if not case_id or not isinstance(case_id, str):
            raise SystemExit(f"{path}:{line_no}: case is missing id")
        if case_id in seen:
            raise SystemExit(f"{path}:{line_no}: duplicate case id {case_id}")
        seen.add(case_id)
        cases.append(row)
    return cases


def load_predictions(path: Path) -> dict[str, dict]:
    found: dict[str, dict] = {}
    duplicates: list[str] = []
    for line_no, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{line_no}: {exc}") from exc
        case_id = row.get("id")
        if not case_id or not isinstance(case_id, str):
            raise SystemExit(f"{path}:{line_no}: prediction is missing id")
        if case_id in found:
            duplicates.append(case_id)
        found[case_id] = row
    for case_id in duplicates:
        print(f"warning: duplicate prediction for {case_id}; last one wins", file=sys.stderr)
    return found


def accepted_agents(expected: dict) -> set[str]:
    names: set[str] = set()
    agent = expected.get("agent")
    if isinstance(agent, str) and agent.strip():
        names.add(agent.strip().lower())
    for name in expected.get("acceptable_agents") or []:
        if isinstance(name, str) and name.strip():
            names.add(name.strip().lower())
    return names


def prediction_action(row: dict | None) -> str:
    if row is None:
        return "missing"
    action = row.get("action")
    if action in ACTIONS:
        return str(action)
    return "other"


def prediction_agent(row: dict | None) -> str | None:
    if row is None:
        return None
    agent = row.get("agent")
    if agent is None:
        return None
    if isinstance(agent, str) and agent.strip():
        return agent.strip().lower()
    return None


def prediction_recipients(row: dict) -> tuple[str, ...] | None:
    if "agents" not in row:
        agent = prediction_agent(row)
        return (agent,) if agent else None
    agents = row["agents"]
    if row.get("agent") is not None or not isinstance(agents, list) or not agents:
        return None
    if any(not isinstance(name, str) or not name.strip() for name in agents):
        return None
    return tuple(name.strip().lower() for name in agents)


def recipient_errors(row: dict | None, expected: dict) -> tuple[bool, bool]:
    """Report missing and extra recipients for a case with an exact group."""
    gold = {name.strip().lower() for name in expected["agents"]}
    recipients = prediction_recipients(row) if row and prediction_action(row) == "delegate" else None
    actual = set(recipients or ())
    missing = bool(gold - actual)
    extra = bool(actual - gold) or (recipients is not None and len(recipients) > len(actual))
    return missing, extra


def is_correct(row: dict | None, expected: dict) -> bool:
    if row is None:
        return False
    action = prediction_action(row)
    gold = expected.get("action")
    if "agents" in expected:
        return action == gold == "delegate" and not any(recipient_errors(row, expected))
    if action == "delegate":
        recipients = prediction_recipients(row)
        return gold in {"delegate", "clarify"} and (
            recipients is not None and len(recipients) == 1 and recipients[0] in accepted_agents(expected)
        )
    return action == gold


def is_wrong_agent(row: dict | None, expected: dict) -> bool:
    if row is None or prediction_action(row) != "delegate":
        return False
    recipients = prediction_recipients(row)
    if recipients is None:
        return True
    if "agents" in expected:
        return recipient_errors(row, expected)[1]
    return len(recipients) != 1 or recipients[0] not in accepted_agents(expected)


def is_over_clarify(row: dict | None, expected: dict) -> bool:
    if row is None:
        return False
    return prediction_action(row) == "clarify" and expected.get("action") != "clarify"


def rate(hits: int, total: int) -> float:
    if total == 0:
        return 0.0
    return hits / total


def fmt(hits: int, total: int) -> str:
    return f"{rate(hits, total):.3f}\t{hits}/{total}"


def render(cases: list[dict], preds: dict[str, dict]) -> tuple[str, int, float, float]:
    missing = [case["id"] for case in cases if case["id"] not in preds]
    unknown = sorted(set(preds) - {case["id"] for case in cases})

    correct = 0
    wrong_agent = 0
    over_clarify = 0
    exact_cases = missing_recipients = extra_recipients = 0
    by_roster: dict[str, list[int]] = {}
    by_tag: dict[str, list[int]] = {}
    labels: list[str] = list(ACTIONS)
    matrix: dict[tuple[str, str], int] = {}

    for case in cases:
        expected = case["expected"]
        row = preds.get(case["id"])
        ok = is_correct(row, expected)
        correct += int(ok)
        wrong_agent += int(is_wrong_agent(row, expected))
        over_clarify += int(is_over_clarify(row, expected))
        if "agents" in expected:
            exact_cases += 1
            missing_recipient, extra_recipient = recipient_errors(row, expected)
            missing_recipients += int(missing_recipient)
            extra_recipients += int(extra_recipient)

        roster = str(case.get("roster", ""))
        bucket = by_roster.setdefault(roster, [0, 0])
        bucket[0] += int(ok)
        bucket[1] += 1
        for tag in case.get("tags") or []:
            tag_bucket = by_tag.setdefault(str(tag), [0, 0])
            tag_bucket[0] += int(ok)
            tag_bucket[1] += 1

        gold = str(expected.get("action", "other"))
        pred_action = prediction_action(row)
        for label in (gold, pred_action):
            if label not in labels:
                labels.append(label)
        matrix[(gold, pred_action)] = matrix.get((gold, pred_action), 0) + 1

    total = len(cases)
    accuracy = rate(correct, total)
    wrong_rate = rate(wrong_agent, total)
    lines = [
        f"cases\t{total}",
        f"missing\t{len(missing)}",
        f"accuracy\t{fmt(correct, total)}",
        f"wrong_agent_rate\t{fmt(wrong_agent, total)}",
        f"over_clarify_rate\t{fmt(over_clarify, total)}",
    ]
    if exact_cases:
        lines.extend(
            [
                f"missing_recipient_rate\t{fmt(missing_recipients, exact_cases)}",
                f"extra_recipient_rate\t{fmt(extra_recipients, exact_cases)}",
            ]
        )
    lines.extend(["", "roster"])
    for name in sorted(by_roster):
        hits, count = by_roster[name]
        lines.append(f"{name}\t{fmt(hits, count)}")
    lines.append("")
    lines.append("tag")
    for name in sorted(by_tag):
        hits, count = by_tag[name]
        lines.append(f"{name}\t{fmt(hits, count)}")
    lines.append("")
    header = "confusion\t" + "\t".join(labels)
    lines.append(header)
    for gold in labels:
        cells = [str(matrix.get((gold, pred), 0)) for pred in labels]
        lines.append(gold + "\t" + "\t".join(cells))
    if missing:
        lines.append("")
        lines.append("missing_ids\t" + ",".join(missing))
    if unknown:
        print(
            "warning: predictions with no gold case: " + ", ".join(unknown),
            file=sys.stderr,
        )
    return "\n".join(lines) + "\n", len(missing), accuracy, wrong_rate


def main() -> None:
    parser = argparse.ArgumentParser(description="Score Demarly router predictions.")
    parser.add_argument("predictions", type=Path, help="JSONL of id, action, agent or agents, confidence")
    parser.add_argument(
        "--cases",
        type=Path,
        default=ROOT / "cases.jsonl",
        help="Gold JSONL (default: cases.jsonl beside this script)",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=None,
        help="Exit 1 if accuracy is below this fraction",
    )
    parser.add_argument(
        "--max-wrong-agent",
        type=float,
        default=None,
        help="Exit 1 if the wrong-agent rate is above this fraction",
    )
    args = parser.parse_args()

    if not args.cases.is_file():
        raise SystemExit(f"cases file not found: {args.cases}")
    if not args.predictions.is_file():
        raise SystemExit(f"predictions file not found: {args.predictions}")

    cases = load_cases(args.cases)
    preds = load_predictions(args.predictions)
    report, missing, accuracy, wrong_rate = render(cases, preds)
    sys.stdout.write(report)

    failed_threshold = False
    if args.min_accuracy is not None and accuracy < args.min_accuracy:
        print(
            f"gate: accuracy {accuracy:.3f} < {args.min_accuracy:.3f}",
            file=sys.stderr,
        )
        failed_threshold = True
    if args.max_wrong_agent is not None and wrong_rate > args.max_wrong_agent:
        print(
            f"gate: wrong_agent_rate {wrong_rate:.3f} > {args.max_wrong_agent:.3f}",
            file=sys.stderr,
        )
        failed_threshold = True
    if missing:
        raise SystemExit(2)
    if failed_threshold:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
