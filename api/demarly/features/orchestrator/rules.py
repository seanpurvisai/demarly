import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from .cards import Card
from .schemas import Candidate, Decision, ModelDecision, Reason

AnswerKind = Literal["status", "agents", "kb"]

_SLASH = re.compile(r"^/(status|agents|ask|kb)(?=\s|$)", re.I)
_AT = re.compile(r"(?<![\w@./+%\-])@")
_LEADING_UNKNOWN = re.compile(r"^@[\w-]+")
_BROADCAST_MENTION = re.compile(r"(?:everyone|all)(?![\w@]|-\w|\.\w)", re.I)
_BROADCAST_TARGET = r"(?:each agent|every agent|all (?:my )?agents)"
_BROADCAST_REQUEST = re.compile(rf"\b{_BROADCAST_TARGET}\b", re.I)
_BROADCAST_ASK = re.compile(rf"^(?:please )?ask {_BROADCAST_TARGET} to\s+", re.I)
_BROADCAST_MESSAGE = re.compile(
    rf"^(?:please )?send (?:a )?message to {_BROADCAST_TARGET} asking them\s+what they know\b", re.I
)
_NAME_SEPARATOR = re.compile(r"[\s_-]+")
_TOKEN = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
_ROSTER = re.compile(
    r"\b(?:who(?:'?s| is| are)\s+(?:connected|online|offline|paused|working|available)"
    r"|which agents|agents are|(?:is anyone|is [\w-]+) (?:connected|online|offline|paused|working)"
    r"|(?:on the|our) roster)\b",
    re.I,
)
_STATUS = re.compile(
    r"\b(?:open handoffs?|handoff status|status of\b.{0,40}\bhandoffs?"
    r"|what(?:'s| is) everyone doing|what are the agents doing)\b",
    re.I,
)
_KB = re.compile(
    r"\b(?:(?:(?:in|on)\s+)?(?:the\s+)?(?:knowledge[\s-]?base|kb|wiki))\b",
    re.I,
)
_NEGATIVE_CAPABILITY = re.compile(r"\b(?:does not|doesn't|cannot|can't)\b", re.I)
_STOP = frozenset(
    """
    a an and are as at be been being but by can could did do does doing done for from had has have how
    i if in into is it its me my no nor not of on or our so than that the their them then there these
    they this those to up us was we were what when where which who why will with would you your
    about across after again ahead all also already always another any anything around ask asked asking
    back bad based before best bit build builds call calls can check checks close closes closed code
    change changes coding come could day days does doesn't down draft drafting drafts edit editing edits enough etc
    ever every everything file files first fix fixed fixes fixing found from full get give go going good
    got great handle handles handling help here hey hello house including inside job jobs just keep keeps
    kind know knows last later let lets lie like line lines list lists long look looking looks lot lots
    made make makes many maybe more most move moves much near need needs never new next now off old
    okay only onto open opens other out over own part pass people per perhaps person please put read
    reading reads really review reviews right run running runs same send sent set sets short simple
    small some someone something sort still stuff such sure take takes taking talk task tasks tell
    thank thanks thing things think today tomorrow tonight too try under update updates use used using
    very via want wants way week weekly well while within without work working works write writes
    writing yet app apps chat message messages agent agents add few because able human founder already
    monday tuesday wednesday thursday friday saturday sunday whats heres dont isnt doesnt youre
    arent cant didnt wanna gonna basically actually nothing missing one two three four five
    """.split()  # noqa: SIM905
)


@dataclass(frozen=True)
class OpenHandoff:
    """One open handoff in the thread. `waiting` is true while its agent is waiting for an answer."""

    handoff_id: str
    agent_id: str
    state: str
    title: str = ""
    question: str = ""

    @property
    def waiting(self) -> bool:
        return self.state == "needs_input"


@dataclass(frozen=True)
class ThreadContext:
    summary: str = ""
    open_handoff_agent_id: str | None = None
    open_handoffs: tuple[OpenHandoff, ...] = ()


def _open_handoffs(thread: ThreadContext) -> tuple[OpenHandoff, ...]:
    if thread.open_handoffs:
        return thread.open_handoffs
    if thread.open_handoff_agent_id:
        # A context built with only the single-agent field carries no state: treat it as a follow-up.
        return (OpenHandoff("", thread.open_handoff_agent_id, "working"),)
    return ()


@dataclass(frozen=True)
class Match:
    card: Card
    score: float
    terms: tuple[str, ...]

    def candidate(self) -> Candidate:
        return Candidate(agent_id=self.card.agent_id, name=self.card.name, score=round(self.score, 3))


@lru_cache(maxsize=512)
def _mention_pattern(name: str) -> re.Pattern[str]:
    parts = _NAME_SEPARATOR.split(name.strip())
    spelling = r"[\s_-]+".join(re.escape(part) for part in parts)
    return re.compile(rf"{spelling}(?![\w@]|[-_]\w|\.\w)", re.I)


def mentions(text: str, cards: list[Card]) -> tuple[list[Card], bool, str]:
    targets: dict[str, Card] = {}
    broadcast = False
    parts = []
    cursor = 0
    for marker in _AT.finditer(text):
        if marker.start() < cursor:
            continue
        offset = marker.end()
        matches = [(match.end(), card) for card in cards if (match := _mention_pattern(card.name).match(text, offset))]
        end, card = max(matches, key=lambda item: item[0], default=(offset, None))
        broadcast_match = _BROADCAST_MENTION.match(text, offset)
        if broadcast_match and broadcast_match.end() >= end:
            broadcast = True
            end = broadcast_match.end()
        elif card is not None:
            targets.setdefault(card.agent_id, card)
        else:
            continue
        # Eat an adjacent address separator while retaining the original task's line breaks.
        parts.append(text[cursor : marker.start()].rstrip(" \t"))
        tail = re.match(r"[ \t]*[:,;]?[ \t]*", text[end:])
        assert tail is not None
        cursor = end + tail.end()
        if parts[-1] and cursor < len(text) and text[cursor] not in " \t\r\n.,!?)]}":
            parts.append(" ")
    parts.append(text[cursor:])
    return list(targets.values()), broadcast, "".join(parts).strip(" \t\r\n,:;-")


def broadcast_brief(text: str) -> str:
    """Unwrap common delivery instructions so the selected agent answers for itself."""
    if match := _BROADCAST_MESSAGE.match(text):
        return "Say what you know" + text[match.end():]
    if (match := _BROADCAST_ASK.match(text)) and (brief := text[match.end():].strip()):
        return brief[0].upper() + brief[1:]
    return text


def answer_intent(text: str) -> tuple[AnswerKind, str] | None:
    text = text.strip().replace("\u2019", "'").replace("\u2018", "'")
    slash = _SLASH.match(text)
    if slash:
        command = slash.group(1).lower()
        if command == "status":
            return "status", ""
        if command == "agents":
            return "agents", ""
        query = text[slash.end() :].strip()
        if command == "ask":
            query = re.sub(r"^kb(?:\s+|$)", "", query, flags=re.I)
        return "kb", query
    if _STATUS.search(text):
        return "status", ""
    if _ROSTER.search(text):
        return "agents", ""
    if (match := _KB.search(text)) and re.search(
        r"\b(?:look up|find|search|check|what|where|show|pull up|do we have)\b", text, re.I
    ):
        before = text[: match.start()].strip()
        after = re.sub(r"^(?:for|about|on)\s+", "", text[match.end() :].strip(), flags=re.I)
        before = re.sub(r"^(?:please\s+)?(?:look up|find|search|check|what do we have)\s*", "", before, flags=re.I)
        return "kb", (after or before).strip(" ?")
    return None


def _tokens(text: str) -> set[str]:
    tokens = set()
    for raw in _TOKEN.findall(text.casefold()):
        for word in (raw, *raw.split("-")):
            stem = word[:-1] if len(word) >= 5 and word.endswith("s") and not word.endswith("ss") else word
            if len(stem) >= 3 and word not in _STOP and stem not in _STOP:
                tokens.add(stem)
    return tokens


def rank(text: str, cards: list[Card]) -> list[Match]:
    docs = []
    for card in cards:
        if card.routable:
            positive = [
                sentence
                for sentence in re.split(r"(?<=[.!?])\s+", card.capabilities)
                if not _NEGATIVE_CAPABILITY.search(sentence)
            ]
            docs.append((card, _tokens(" ".join([card.name, card.title, *positive]))))
    frequency = Counter(token for _, tokens in docs for token in tokens)
    # A trailing exclusion such as ", not mail" is not positive evidence for an agent.
    query = _tokens(re.split(r"[,;]\s*(?:but\s+)?not\s+", text, maxsplit=1, flags=re.I)[0])
    matches = []
    for card, tokens in docs:
        common = sorted(query & tokens)
        score = sum(math.log((len(docs) + 1) / (frequency[token] + 1)) for token in common)
        matches.append(Match(card, score, tuple(common)))
    return sorted(matches, key=lambda item: (-item.score, item.card.name.casefold(), item.card.agent_id))


def _target(card: Card, brief: str, reason: Reason, confidence: float) -> Decision:
    if not card.routable:
        return Decision(
            action="clarify",
            brief=brief,
            reason=reason,
            confidence=confidence,
            candidates=[Candidate(agent_id=card.agent_id, name=card.name, score=0.0)],
        )
    return Decision(
        action="delegate",
        agent_id=card.agent_id,
        agent_name=card.name,
        brief=brief,
        confidence=confidence,
        reason=reason,
    )


def _for_agent(thread: ThreadContext, card: Card, reason: Reason) -> Reason:
    """A selected agent with an open handoff takes the brief as a reply, not as a new task."""
    if any(handoff.agent_id == card.agent_id for handoff in _open_handoffs(thread)):
        return "follow_up"
    return reason


def _reply_choice(text: str, handoffs: list[OpenHandoff], cards: list[Card]) -> Decision | None:
    by_id = {card.agent_id: card for card in cards}
    candidates = [
        Candidate(agent_id=handoff.agent_id, name=by_id[handoff.agent_id].name, score=None)
        for handoff in handoffs
        if handoff.agent_id in by_id
    ]
    if not candidates:
        return None
    return Decision(action="clarify", brief=text, confidence=0.5, reason="follow_up", candidates=candidates, reply=True)


def fixed_decision(
    text: str, thread: ThreadContext, cards: list[Card], *, suggest_broadcast: bool = True
) -> Decision | None:
    text = text.strip()
    targets, broadcast, brief = mentions(text, cards)
    open_handoffs = _open_handoffs(thread)
    if targets or broadcast:
        if not brief:
            return Decision(action="clarify", brief="", confidence=0.99, reason="mention")
        if broadcast:
            targets = [card for card in cards if card.broadcast_eligible]
        elif len(targets) == 1:
            card = targets[0]
            return _target(card, brief, _for_agent(thread, card, "mention"), 0.99)
        if not targets:
            return Decision(action="clarify", brief=brief, confidence=0.99, reason="mention")
        return Decision(
            action="delegate",
            agent_ids=[card.agent_id for card in targets],
            brief=brief,
            confidence=0.99,
            reason="mention",
        )
    intent = answer_intent(text)
    if intent and (_SLASH.match(text) or intent[0] in {"status", "agents"}):
        # Status and roster lookups read the workspace and leave open questions untouched.
        return Decision(action="answer", brief=text, confidence=1.0 if _SLASH.match(text) else 0.9, reason="command")
    if _LEADING_UNKNOWN.match(text):
        return Decision(
            action="clarify",
            brief=text,
            confidence=0.0,
            reason="mention",
            candidates=[item.candidate() for item in rank(text, cards)[:3]],
        )
    if suggest_broadcast and _BROADCAST_REQUEST.search(text) and not intent:
        return Decision(
            action="clarify",
            brief=broadcast_brief(text),
            confidence=0.99,
            reason="keyword",
            candidates=[item.candidate() for item in rank(text, cards)[:3]],
            suggest_all_agents=True,
        )
    if open_handoffs:
        waiting = [handoff for handoff in open_handoffs if handoff.waiting]
        if len(waiting) == 1:
            card = next((card for card in cards if card.agent_id == waiting[0].agent_id), None)
            if card is not None:
                return _target(card, text, "follow_up", 0.95)
        elif len(waiting) > 1:
            if (choice := _reply_choice(text, waiting, cards)) is not None:
                return choice
        elif len(open_handoffs) == 1:
            card = next((card for card in cards if card.agent_id == open_handoffs[0].agent_id), None)
            if card is not None:
                return _target(card, text, "follow_up", 0.95)
        else:
            if (choice := _reply_choice(text, list(open_handoffs), cards)) is not None:
                return choice
    if intent:
        return Decision(action="answer", brief=text, confidence=0.9, reason="command")
    eligible = [card for card in cards if card.routable]
    if len(eligible) == 1:
        return _target(eligible[0], text, "single_agent", 0.93)
    return None


def decide(
    text: str,
    thread: ThreadContext,
    cards: list[Card],
    *,
    recommendation: ModelDecision | None = None,
    attempted_model: bool = False,
    threshold: float = 0.6,
) -> Decision:
    """Select one action without I/O. A model recommendation is optional evidence."""
    text = text.strip()
    if fixed := fixed_decision(text, thread, cards, suggest_broadcast=not attempted_model):
        return fixed
    ranked = rank(text, cards)
    choices = [item.candidate() for item in ranked[:3]]
    if recommendation and recommendation.confidence >= threshold:
        if recommendation.action == "delegate":
            offered = ranked[:5] if len(cards) > 8 else ranked
            for match in offered:
                if match.card.name.casefold() == (recommendation.agent or "").strip().casefold():
                    return _target(
                        match.card, text, _for_agent(thread, match.card, "model"), recommendation.confidence
                    )
        elif not recommendation.agent and (
            recommendation.action == "clarify" or any(query.strip() for query in recommendation.kb_queries)
        ):
            return Decision(
                action=recommendation.action,
                brief=text,
                confidence=recommendation.confidence,
                reason="model",
                candidates=choices if recommendation.action == "clarify" else [],
            )
    reason: Reason = "fallback" if attempted_model else "keyword"
    best = ranked[0].score if ranked else 0.0
    runner_up = ranked[1].score if len(ranked) > 1 else 0.0
    # Two distinctive terms are sufficient even in a two-card roster, where IDF is lower.
    minimum = 2 * math.log(3 / 2) if len(ranked) == 2 else 1.0
    if best >= minimum and runner_up < best * 0.67:
        card = ranked[0].card
        return _target(card, text, _for_agent(thread, card, reason), round(0.55 + 0.35 * (1 - runner_up / best), 2))
    return Decision(action="clarify", brief=text, confidence=0.34, reason=reason, candidates=choices)
