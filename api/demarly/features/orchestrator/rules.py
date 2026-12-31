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
_UNKNOWN_NAME = re.compile(r"[\w-]+")
_LEADING_UNKNOWN = re.compile(r"^@[\w-]+")
_BROADCAST_MENTION = re.compile(r"(?:everyone|all)(?![\w@]|-\w|\.\w)", re.I)
_BROADCAST_TARGET = r"(?:each agent|every agent|all (?:my )?agents)"
_BROADCAST_REQUEST = re.compile(rf"\b{_BROADCAST_TARGET}\b", re.I)
_BROADCAST_ASK = re.compile(rf"^(?:please )?ask {_BROADCAST_TARGET} to\s+", re.I)
_BROADCAST_MESSAGE = re.compile(
    rf"^(?:please )?send (?:a )?message to {_BROADCAST_TARGET} asking them\s+what they know\b", re.I
)
_EXCEPT = (
    r"(?:except(?:ing)?|excluding|exclude|skip|leave out|without|instead of|rather than|other than"
    r"|apart from|aside from)(?:[ \t]+(?:for|to))?"
)
_EXCLUSION = re.compile(
    r"[ \t]*+(?:[,;][ \t]*+)?(?:\b(?:but|and|or)[ \t]+)?"
    r"(?:(?P<audience>\b(?:every(?:one|body)|any(?:one|body)|(?:all|any|each|every)(?:[ \t]+(?:my|the|our))?"
    r"[ \t]+agents?))[ \t]*,?[ \t]*)?"
    r"\b(?:(?P<not>not(?:[ \t]+(?:to|for|with|from|by|via|about))?)"
    rf"|(?P<except>{_EXCEPT})|(?P<but>but))[ \t]+$",
    re.I,
)
_NOT_AN_EXCLUSION = re.compile(r"\b(?:why|if|whether or)[ \t]+$", re.I)
_NEGATED_CLAUSE = re.compile(r"(?:\b(?:not|never|nobody|no one|none|cannot)\b|n['\u2019]t\b)[^.,;:!?\r\n]*$", re.I)
# "Do not ask @X" and "don't send the draft to @X" name who must not get the work.
_NEGATED_DELIVERY = re.compile(
    r"\b(?:(?:do|does|should|must|can|will)[ \t]+not|cannot|(?:do|does|should|must|ca|wo)n['\u2019]?t|never)[ \t]+"
    r"(?:(?:ask|tell|send|message|notify|include|involve|contact|ping|cc|copy|assign|give|share|forward|route"
    r"|delegate|hand|use|email|mention|bother)[ \t]+"
    r"(?:(?:(?!(?:and|but|or|then|just|only|instead|without)\b)[\w'\u2019-]+[ \t]+){0,5}(?:to|with)[ \t]+)?)?$",
    re.I,
)
_BARE_EXCLUSION = re.compile(
    rf"[ \t]*+(?:[,(][ \t]*+)?(?:(?:but|and)[ \t]+)?(?:not|but|(?P<except>{_EXCEPT}))[ \t]+(?=\w)", re.I
)
_BARE_JOIN = re.compile(r"[ \t]*+(?:,[ \t]*+(?:(?:and|or)[ \t]+)?|(?:and|or|nor|&)[ \t]+)(?=\w)", re.I)
_JOIN = re.compile(r"[ \t]*+(?:,[ \t]*+)?(?:(?:and|or|nor|&|/)[ \t]*+)?", re.I)
_POSSESSIVE = re.compile(r"['\u2019]s\b", re.I)
_MENTION_TAIL = re.compile(r"[ \t]*[:,;]?[ \t]*")
_CLOSING = re.compile(r"[ \t]*\)")
_EXCLUSION_TAIL = re.compile(r"[ \t]*+(?:[:,;][ \t]*+)?(?:(?:but|and|just|only)[ \t]+(?=@))?", re.I)
_ADDRESS_LEAD = re.compile(r"\s*+(?:please[ \t]+)?(?:(?:ask|tell|have|get)\b)?[ \t]*+(?:\([ \t]*+)?", re.I)
_ADDRESS_VERB = re.compile(
    r"^(?:please\b[ \t]*)?(?:ask|tell|have|get)\b(?!\s+(?:about|for|if|whether|what|when|where|which|who|why|how)\b)"
    r"(?:\s+to\b)?\s*",
    re.I,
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
class ThreadContext:
    summary: str = ""
    open_handoff_agent_id: str | None = None


@dataclass(frozen=True)
class Match:
    card: Card
    score: float
    terms: tuple[str, ...]

    def candidate(self) -> Candidate:
        return Candidate(agent_id=self.card.agent_id, name=self.card.name, score=round(self.score, 3))


@dataclass(frozen=True)
class Recipients:
    targets: list[Card]
    broadcast: bool
    brief: str
    excluded: frozenset[str] = frozenset()
    has_exclusions: bool = False
    # An exclusion names nobody on the roster, so a broadcast could reach the agent it meant.
    unresolved: bool = False


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    card: Card | None = None
    broadcast: bool = False


@dataclass(frozen=True)
class _Exclusion:
    start: int | None  # Where to cut the brief, or None to keep the owner's wording.
    negated_delivery: bool = False


@lru_cache(maxsize=512)
def _mention_pattern(name: str) -> re.Pattern[str]:
    parts = _NAME_SEPARATOR.split(name.strip())
    spelling = r"[\s_-]+".join(re.escape(part) for part in parts)
    return re.compile(rf"{spelling}(?![\w@]|[-_]\w|\.\w)", re.I)


def _mention_at(text: str, start: int, offset: int, cards: list[Card]) -> _Mention | None:
    matches = [(match.end(), card) for card in cards if (match := _mention_pattern(card.name).match(text, offset))]
    end, card = max(matches, key=lambda item: item[0], default=(offset, None))
    broadcast = _BROADCAST_MENTION.match(text, offset)
    if broadcast and broadcast.end() >= end:
        return _Mention(start, broadcast.end(), broadcast=True)
    if card is None:
        unknown = _UNKNOWN_NAME.match(text, offset)
        return _Mention(start, unknown.end()) if unknown else None
    return _Mention(start, end, card)


def _scan(text: str, cards: list[Card]) -> list[_Mention]:
    found: list[_Mention] = []
    for marker in _AT.finditer(text):
        if found and marker.start() < found[-1].end:
            continue
        if mention := _mention_at(text, marker.start(), marker.end(), cards):
            found.append(mention)
    # Owners also write "@all except Research", without a second @.
    anchors = [(item.end, True) for item in found if item.broadcast]
    anchors += [(match.end(), False) for match in _BROADCAST_REQUEST.finditer(text)]
    for offset, mentioned in anchors:
        cue = _BARE_EXCLUSION.match(text, offset)
        while cue:
            offset = cue.end()
            name = _mention_at(text, offset, offset, cards)
            if name is None or name.card is None:
                # "@all except the new one" names nobody we know. "@all not urgent" is just a task.
                if name and mentioned and cue.re is _BARE_EXCLUSION and cue["except"]:
                    found.append(_Mention(name.start, name.end))
                break
            found.append(name)
            offset = name.end
            cue = _BARE_JOIN.match(text, offset)
    return sorted(found, key=lambda item: item.start)


def _exclusion(text: str, mention: _Mention, previous: _Mention | None, previous_excluded: bool) -> _Exclusion | None:
    """Read the words before a mention. Only an exclusion in the address itself is cut from the brief."""
    base = previous.end if previous else 0
    window = max(base, mention.start - 200)
    head = text[window : mention.start]
    if _NEGATED_DELIVERY.search(head):
        return _Exclusion(None, negated_delivery=True)
    match = _EXCLUSION.search(head)
    if match is None:
        return None
    before = text[base : window + match.start()]
    adjacent = previous is not None and not before.strip(" \t(")
    if match["not"]:
        if _NOT_AN_EXCLUSION.search(head[: match.start("not")]):
            return None
    else:
        if match["but"] and not match["audience"] and not (adjacent and previous.broadcast):
            return None
        # "Do not ask anyone except @X" and "do not ask @all except @X" both select X.
        if previous_excluded if adjacent else _NEGATED_CLAUSE.search(head[: match.start()]):
            return None
    in_address = adjacent or (previous is None and _ADDRESS_LEAD.fullmatch(before))
    return _Exclusion(window + match.start() if in_address else None)


def mentions(text: str, cards: list[Card]) -> Recipients:
    targets: dict[str, Card] = {}
    excluded: set[str] = set()
    broadcast = broadcast_excluded = unresolved = has_exclusions = False
    cuts: list[tuple[int, int, bool]] = []
    previous: _Mention | None = None
    group: _Exclusion | None = None
    for mention in _scan(text, cards):
        joined = (
            group is not None
            and previous is not None
            and not previous.broadcast
            and not mention.broadcast
            and _JOIN.fullmatch(text, previous.end, mention.start)
        )
        if not joined:
            group = _exclusion(text, mention, previous, group is not None)
        previous = mention
        if group is None:
            if mention.broadcast:
                broadcast = True
            elif mention.card:
                targets.setdefault(mention.card.agent_id, mention.card)
            else:
                continue
            cuts.append((mention.start, mention.end, False))
            continue
        known = mention.broadcast or mention.card is not None
        if mention.broadcast:
            broadcast_excluded = True
        elif mention.card:
            excluded.add(mention.card.agent_id)
        elif group.negated_delivery:
            continue  # "do not mention @competitor" is part of the task.
        else:
            unresolved = True
        has_exclusions = True
        if group.start is not None:
            if joined and cuts and cuts[-1][2]:
                cuts.pop()
            if known and not _POSSESSIVE.match(text, mention.end):
                cuts.append((group.start, mention.end, True))
            else:
                group = _Exclusion(None)
    return Recipients(
        targets=[card for card in targets.values() if card.agent_id not in excluded],
        broadcast=broadcast and not broadcast_excluded,
        brief=_brief(text, cuts),
        excluded=frozenset(excluded),
        has_exclusions=has_exclusions,
        unresolved=unresolved,
    )


def _brief(text: str, cuts: list[tuple[int, int, bool]]) -> str:
    parts = []
    cursor = 0
    for start, end, exclusion in cuts:
        kept = text[cursor : max(cursor, start)].rstrip(" \t")
        if exclusion and kept.endswith("(") and (closing := _CLOSING.match(text, end)):
            kept = kept[:-1].rstrip(" \t")
            end = closing.end()
        # Eat an adjacent address separator while retaining the original task's line breaks.
        parts.append(kept)
        tail = (_EXCLUSION_TAIL if exclusion else _MENTION_TAIL).match(text, end)
        assert tail is not None
        cursor = tail.end()
        if parts[-1] and cursor < len(text) and text[cursor] not in " \t\r\n.,!?)]}":
            parts.append(" ")
    parts.append(text[cursor:])
    brief = "".join(parts).strip(" \t\r\n,:;-")
    if any(exclusion for _, _, exclusion in cuts) and _ADDRESS_LEAD.fullmatch(text, 0, cuts[0][0]):
        # "Ask @X, not @Y, to check this" addresses the Desk. The agent only needs "check this".
        brief = _ADDRESS_VERB.sub("", brief, count=1)
    return brief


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


def _mention_decision(to: Recipients, cards: list[Card]) -> Decision:
    clarify = Decision(
        action="clarify", brief=to.brief, confidence=0.99, reason="mention", has_exclusions=to.has_exclusions
    )
    if not to.brief:
        return clarify
    allowed = [card for card in cards if card.agent_id not in to.excluded]
    targets = to.targets
    if to.broadcast:
        targets = [] if to.unresolved else [card for card in allowed if card.broadcast_eligible]
    elif len(targets) == 1:
        decision = _target(targets[0], to.brief, "mention", 0.99)
        return decision.model_copy(update={"has_exclusions": to.has_exclusions})
    if not targets:
        candidates = [item.candidate() for item in rank(to.brief, allowed)[:3]] if to.has_exclusions else []
        return clarify.model_copy(update={"candidates": candidates})
    return Decision(
        action="delegate",
        agent_ids=[card.agent_id for card in targets],
        brief=to.brief,
        confidence=0.99,
        reason="mention",
        has_exclusions=to.has_exclusions,
    )


def fixed_decision(
    text: str, thread: ThreadContext, cards: list[Card], *, suggest_broadcast: bool = True
) -> Decision | None:
    text = text.strip()
    to = mentions(text, cards)
    if to.targets or to.broadcast or to.has_exclusions:
        return _mention_decision(to, cards)
    intent = answer_intent(text)
    if intent and _SLASH.match(text):
        return Decision(action="answer", brief=text, confidence=1.0, reason="command")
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
    if thread.open_handoff_agent_id:
        for card in cards:
            if card.agent_id == thread.open_handoff_agent_id:
                return _target(card, text, "follow_up", 0.95)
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
                    return _target(match.card, text, "model", recommendation.confidence)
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
        return _target(ranked[0].card, text, reason, round(0.55 + 0.35 * (1 - runner_up / best), 2))
    return Decision(action="clarify", brief=text, confidence=0.34, reason=reason, candidates=choices)
