"""Rules-and-keywords baseline for the Demarly router eval.

No model. Decision order, from docs/build/ROUTER.md:

1. An @name mention of a roster agent wins, whatever that agent's status is.
2. Slash commands /status, /ask, and /kb are answered by Demarly.
3. A reply in a thread with an open handoff goes to that agent.
4. A natural-language question about who is connected, handoff status, or a
   knowledge-base lookup is answered by Demarly.
5. A workspace with one routable agent (ready or working) goes to that agent.
6. Otherwise score keyword overlap against each routable agent's name, title,
   and capabilities. Offline and paused agents are left out of this step.
   Clarify when nothing matches, the match is a single weak token, or the top
   two scores are close.

Capabilities text after a "Does not ..." sentence is ignored so disclaimers
do not attract the tasks they reject.

Usage:
    python baseline_rules.py > predictions.baseline.jsonl
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

ROUTABLE = frozenset({"ready", "working"})
# Second place within this fraction of first place means the choice card.
CLOSE_RATIO = 0.67
# One rare capability noun is enough; glue words fall under this.
MIN_SCORE = 1.0

# Glue, plus verbs every card would otherwise share. The score should move
# when a capability noun matches, not when the user says "draft" or "fix".
STOP = frozenset(
    {
        "a", "an", "the", "and", "or", "for", "of", "in", "on", "to", "with",
        "from", "into", "onto", "about", "than", "then", "that", "this", "these",
        "those", "it", "its", "be", "is", "am", "are", "was", "were", "been",
        "being", "do", "does", "did", "done", "doing", "have", "has", "had",
        "not", "no", "nor", "but", "if", "so", "as", "at", "by", "we", "you",
        "your", "yours", "me", "my", "our", "ours", "they", "them", "their",
        "there", "here", "who", "whom", "what", "which", "when", "where", "how",
        "why", "can", "could", "would", "should", "will", "just", "also", "only",
        "any", "all", "per", "via", "too", "very", "really", "please", "thanks",
        "thank", "hey", "hi", "hello", "ok", "okay", "pls", "thx", "gonna",
        "wanna", "im", "ive", "id", "dont", "doesnt", "didnt", "cant", "wont",
        "isnt", "arent", "wasnt", "werent", "thats", "whats", "heres", "youre",
        "theyre", "someone", "something", "thing", "things", "best", "use",
        "used", "using", "make", "makes", "made", "get", "got", "let", "put",
        "keep", "keeps", "such", "like", "over", "under", "after", "before",
        "again", "still", "right", "left", "other", "another", "some", "more",
        "most", "much", "many", "few", "able", "across", "because", "while",
        "ask", "asked", "asking", "tell", "told", "send", "sent", "give",
        "given", "want", "wants", "need", "needs", "help", "look", "looks",
        "looking", "take", "takes", "taking", "back", "off", "out", "now",
        "today", "tomorrow", "tonight", "monday", "tuesday", "wednesday",
        "thursday", "friday", "saturday", "sunday", "week", "weekly", "last",
        "next", "new", "old", "good", "bad", "same", "own", "set", "sets",
        "run", "runs", "running", "add", "adds", "bit", "lot", "lots", "one",
        "two", "three", "four", "five", "founder", "people", "person", "human",
        "file", "files", "work", "works", "working", "check", "checks", "list",
        "lists", "line", "lines", "draft", "drafts", "drafting", "write",
        "writes", "writing", "edit", "edits", "editing", "build", "builds",
        "open", "opens", "fix", "fixes", "fixed", "fixing", "change", "changes",
        "update", "updates", "handle", "handles", "handling", "code",
        "codes", "coding", "app", "apps", "message", "messages", "chat",
        "task", "tasks", "agent", "agents", "simple", "short", "long", "small", "full", "free", "down", "up",
        "read", "reads", "reading", "knows", "know", "based", "etc", "within",
        "without", "around", "already", "yet", "ever",
        "never", "always", "maybe", "perhaps", "actually", "basically",
        "day", "days", "pass", "review", "reviews", "first", "ahead", "itself",
        "jobs", "job", "move", "moves", "house", "close", "closes", "closed",
        "including", "especially", "inside", "anything", "everything", "nothing",
        "kind", "sort", "way", "ways", "stuff", "lets", "yeah", "yep", "nope",
        "nah", "huh",
    }
)

MENTION_RE = re.compile(r"@([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)")
SLASH_RE = re.compile(r"^/(?:status|ask|kb)\b", re.I)
DOES_NOT_RE = re.compile(r"\bdoes not\b", re.I)
TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

STATUS_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"\bwho(?:'?s| is|s| are|re)\s+(?:connected|online|offline|paused|working|available)\b",
        r"\bwhich agents\b",
        r"\bagents are\b",
        r"\bwho is (?:paused|working|offline|online|connected)\b",
        r"\bis anyone (?:paused|offline|online|working|connected)\b",
        r"\bis (?!not\b)[a-z0-9-]+ (?:online|offline|paused|working|connected)\b",
        r"\bopen handoffs?\b",
        r"\bhandoff status\b",
        r"\bstatus of\b.{0,40}\bhandoffs?\b",
        r"\bwhat(?:'s| is) everyone doing\b",
        r"\bwhat are the agents doing\b",
        r"\b(?:on|our) the roster\b",
        r"\bour roster\b",
    )
)
KB_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"\bknowledge[\s-]?base\b",
        r"\b(?:in|on) the (?:kb|wiki)\b",
        r"\b(?:look up|find|search|check)\b.{0,80}\b(?:kb|wiki)\b",
        r"\bwhat do we have\b.{0,50}\b(?:kb|wiki|knowledge[\s-]?base)\b",
    )
)


def load_json(path: Path) -> object:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8-sig")
    elif b"\x00" in raw[:200]:
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8")
    return json.loads(text)


def load_rosters(path: Path | None = None) -> dict[str, list[dict]]:
    data = load_json(path or (ROOT / "rosters.json"))
    if not isinstance(data, dict):
        raise SystemExit("rosters.json must be an object of roster name -> cards")
    # Compact form (name lists plus an agents map) expands to card lists.
    catalog = data.get("agents")
    if isinstance(catalog, dict):
        rosters: dict[str, list[dict]] = {}
        for key, value in data.items():
            if key == "agents":
                continue
            if not isinstance(value, list):
                raise SystemExit(f"roster {key} must be a list")
            cards = []
            for item in value:
                if isinstance(item, str):
                    if item not in catalog:
                        raise SystemExit(f"roster {key}: unknown agent {item}")
                    cards.append(catalog[item])
                else:
                    cards.append(item)
            rosters[key] = cards
        return rosters
    return data


def load_cases(path: Path | None = None) -> list[dict]:
    target = path or (ROOT / "cases.jsonl")
    raw = target.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8-sig")
    elif b"\x00" in raw[:200]:
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8")
    cases = []
    for line_no, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            cases.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{target}:{line_no}: {exc}") from exc
    return cases


def capability_text(capabilities: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", capabilities.strip())
    return " ".join(part for part in parts if part and not DOES_NOT_RE.search(part))


def card_blob(card: dict) -> str:
    return " ".join(
        (
            str(card.get("name", "")),
            str(card.get("title", "")),
            capability_text(str(card.get("capabilities", ""))),
        )
    )


def tokenize(text: str) -> set[str]:
    folded = (
        text.lower()
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("`", "'")
    )
    found: set[str] = set()
    for raw in TOKEN_RE.findall(folded):
        forms = [raw]
        if "-" in raw:
            forms.extend(raw.split("-"))
        normalized: list[str] = []
        for form in forms:
            # One point per word. Keep the stem so "notes" and "note" meet,
            # and do not also keep the plural beside it.
            if len(form) >= 5 and form.endswith("s") and not form.endswith("ss"):
                form = form[:-1]
            normalized.append(form)
        for form in normalized:
            if len(form) < 3 or form in STOP:
                continue
            found.add(form)
    return found


def _index(roster: list[dict]) -> dict[str, dict]:
    return {card["name"].lower(): card for card in roster}


def _routable(roster: list[dict]) -> list[dict]:
    return [card for card in roster if card.get("status") in ROUTABLE]


def keyword_table(message: str, roster: list[dict]) -> list[tuple[float, str, set[str]]]:
    """IDF-weighted overlap for routable agents, highest first."""
    eligible = _routable(roster)
    docs = [(card, tokenize(card_blob(card))) for card in eligible]
    df: dict[str, int] = {}
    for _card, tokens in docs:
        for token in tokens:
            df[token] = df.get(token, 0) + 1
    total = len(docs)
    message_tokens = tokenize(message)
    rows: list[tuple[float, str, set[str]]] = []
    for card, tokens in docs:
        overlap = message_tokens & tokens
        score = 0.0
        for token in overlap:
            score += math.log((total + 1) / (df[token] + 1))
        rows.append((score, card["name"], overlap))
    rows.sort(key=lambda row: (-row[0], row[1]))
    return rows


def _decision(action: str, agent: str | None, confidence: float) -> dict:
    return {
        "action": action,
        "agent": agent,
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
    }


def _is_status(text: str) -> bool:
    return any(pattern.search(text) for pattern in STATUS_RES)


def _is_kb(text: str) -> bool:
    return any(pattern.search(text) for pattern in KB_RES)


def decide(message: str, roster: list[dict], thread: dict | None = None) -> dict:
    """Return action, agent, and confidence for one turn."""
    by_name = _index(roster)
    text = message.replace("\u2019", "'").replace("\u2018", "'")

    for match in MENTION_RE.finditer(text):
        card = by_name.get(match.group(1).lower())
        if card:
            return _decision("delegate", card["name"], 0.99)

    if SLASH_RE.search(text.strip()):
        return _decision("answer", None, 0.97)

    thread = thread or {}
    handoff = thread.get("open_handoff_agent")
    if isinstance(handoff, str) and handoff.lower() in by_name:
        return _decision("delegate", by_name[handoff.lower()]["name"], 0.95)

    if _is_status(text) or _is_kb(text):
        return _decision("answer", None, 0.9)

    routable = _routable(roster)
    if len(routable) == 1:
        return _decision("delegate", routable[0]["name"], 0.93)

    rows = keyword_table(text, roster)
    if not rows or rows[0][0] < MIN_SCORE:
        return _decision("clarify", None, 0.34)
    best = rows[0][0]
    second = rows[1][0] if len(rows) > 1 else 0.0
    if second > 0 and second >= best * CLOSE_RATIO:
        # Close cards: show the choice card instead of guessing.
        margin = (best - second) / best if best else 0.0
        return _decision("clarify", None, round(0.4 + 0.15 * (1 - margin), 2))
    margin = (best - second) / best if best else 0.0
    return _decision("delegate", rows[0][1], 0.55 + 0.35 * margin)


def predict_case(case: dict, rosters: dict[str, list[dict]]) -> dict:
    roster_name = case["roster"]
    if roster_name not in rosters:
        raise SystemExit(f"case {case.get('id')}: unknown roster {roster_name!r}")
    decision = decide(
        str(case.get("message", "")),
        rosters[roster_name],
        case.get("thread"),
    )
    return {"id": case["id"], **decision}


def main() -> None:
    rosters = load_rosters()
    cases = load_cases()
    # PowerShell 5 redirects this stream as UTF-16. score.py accepts that.
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        try:
            out.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    for case in cases:
        line = json.dumps(predict_case(case, rosters), ensure_ascii=False)
        out.write(line + "\n")


if __name__ == "__main__":
    main()
