"""Run the Desk router on the gold fixtures and write score.py predictions."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from baseline_rules import load_cases, load_rosters

from demarly.features.orchestrator.cards import Card
from demarly.features.orchestrator.rules import ThreadContext, decide
from demarly.features.orchestrator.service import evaluate
from demarly.features.orchestrator.settings import env_config


async def predictions(args: argparse.Namespace) -> list[dict]:
    rosters = {name: [Card.from_row(row) for row in rows] for name, rows in load_rosters(args.rosters).items()}
    names_by_id = {name: {card.agent_id: card.name for card in cards} for name, cards in rosters.items()}
    config = env_config() if args.model else None
    if config is not None and config.mode != "model":
        raise SystemExit("--model requires ROUTER_MODEL_BASE_URL and ROUTER_MODEL.")
    result = []
    for case in load_cases(args.cases):
        data = case.get("thread") or {}
        thread = ThreadContext(
            summary=data.get("summary", ""),
            open_handoff_agent_id=data.get("open_handoff_agent"),
            reply_choices=tuple(data.get("reply_choices", ())),
        )
        text = case["message"]
        cards = rosters[case["roster"]]
        decision = (await evaluate(text, thread, cards, config)).decision if config else decide(text, thread, cards)
        row = {
            "id": case["id"],
            "action": decision.action,
            "agent": None if decision.agent_ids else decision.agent_name,
            "confidence": decision.confidence,
        }
        if decision.agent_ids:
            row["agents"] = [names_by_id[case["roster"]][agent_id] for agent_id in decision.agent_ids]
        result.append(row)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--rosters", type=Path)
    parser.add_argument("--output", type=Path, help="UTF-8 JSONL destination. Defaults to stdout.")
    args = parser.parse_args()
    lines = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in asyncio.run(predictions(args)))
    if args.output:
        args.output.write_text(lines, encoding="utf-8")
    else:
        sys.stdout.write(lines)


if __name__ == "__main__":
    main()
