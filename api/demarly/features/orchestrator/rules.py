import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from typing import Literal

from .cards import Card
from .schemas import Candidate, Decision, ModelDecision, Reason

AnswerKind = Literal["status", "agents", "kb"]

_SLASH = re.compile(r"^/(status|agents|ask|kb)(?=\s|$)", re.I)
_LEADING_UNKNOWN = re.compile(r"^@[\w-]+")
_BROADCAST_NAMES = ("everyone", "all")
_BROADCAST_TARGET = r"(?:each agent|every agent|all (?:my )?agents)"
_BROADCAST_REQUEST = re.compile(rf"\b{_BROADCAST_TARGET}\b", re.I)
_BROADCAST_ASK = re.compile(rf"^(?:please )?ask {_BROADCAST_TARGET} to\s+", re.I)
_BROADCAST_MESSAGE = re.compile(
    rf"^(?:please )?send (?:a )?message to {_BROADCAST_TARGET} asking them\s+what they know\b", re.I
)
_AUDIENCE = (
    r"\b(?:every(?:one|body)|any(?:one|body)|(?:(?:all|any|each|every|the|my|our|of|other|whole)[ \t]+){0,4}"
    r"(?:agents?|team))\b"
)
_EXCEPT = (
    r"(?:except(?:ing)?|excluding|exclude|skip|leave out|without|instead of|rather than|other than"
    r"|apart from|aside from)(?:[ \t]+(?:for|to))?"
)
# The words right before a name that rule it out.
_CUE = re.compile(
    r"[ \t]*+(?:[,;][ \t]*+)?(?:\b(?:but|and|or)[ \t]+)?"
    rf"(?:(?P<audience>{_AUDIENCE})[ \t]*,?[ \t]*(?:(?:but|and)[ \t]+)?)?"
    r"\b(?:(?P<not>(?:not|no|neither)(?:[ \t]+(?:to|for|with|from|by|via|about))?)"
    rf"|(?P<except>{_EXCEPT})|(?P<but>but))[ \t]+$",
    re.I,
)
# "Do not ask @X" and "don't send the draft to @X" name who must not get the work.
_NEGATED_DELIVERY = re.compile(
    r"\b(?:(?:do|does|should|must|can|will)[ \t]+not|cannot|(?:do|does|should|must|ca|wo)n['\u2019]?t|never)[ \t]+"
    r"(?:(?P<person>(?:ask|tell|message|notify|contact|ping|email|bother)[ \t]+)|(?:(?:ask|tell|send|message|notify"
    r"|include|involve|contact|cc|copy|assign|give|share|forward|route|delegate|hand|use|email|mention)[ \t]+"
    r"(?P<to>(?:(?!(?:and|but|or|then|just|only|instead|without)\b)[\w'\u2019-]+[ \t]+){0,5}(?:to|with)[ \t]+)?))?$",
    re.I,
)
_LEAVE = re.compile(r"\bleave[ \t]+$", re.I)
_OUT = re.compile(r"[ \t]+out\b", re.I)
_NOT_AN_EXCLUSION = re.compile(r"\b(?:why|if|whether or)[ \t]+$", re.I)
_NEGATED_CLAUSE = re.compile(r"(?:\b(?:not|no|never|nobody|none|cannot)\b|n['\u2019]t\b)[^.,;:!?\r\n]*$", re.I)
_JOIN = re.compile(
    r"[ \t]*+(?P<comma>,[ \t]*+)?(?P<word>(?:and|or|nor|&|/)[ \t]*+(?:(?:to|with|for|either)[ \t]+)?)?", re.I
)
_ALTERNATIVE = re.compile(r"[ \t]*+(?:,[ \t]*+)?(?:and/)?or\b(?:[ \t]+[\w',\u2019-]+){0,3}+[ \t]+", re.I)
_LISTED = re.compile(r"[ \t]*+(?:[,:;.!?)\r\n]|$|(?:and|or|nor|to)\b|&)", re.I)
_EXCEPT_AHEAD = re.compile(rf"[ \t]*+(?:[,(][ \t]*+)?(?:(?:but|and)[ \t]+)?{_EXCEPT}[ \t]+(?=\w)", re.I)
_UNKNOWN_ITEM = re.compile(r"(?:the[ \t]+(?:[\w'\u2019-]+[ \t]+){0,2})?[\w'\u2019-]+[ \t]*:", re.I)
_POSSESSIVE = re.compile(r"['\u2019]s\b", re.I)
_MENTION_TAIL = re.compile(r"[ \t]*[:,;]?[ \t]*")
_CLOSING = re.compile(r"[ \t]*\)")
_EXCLUSION_TAIL = re.compile(r"[ \t]*+(?:[:,;][ \t]*+)?(?:(?:but|and|just|only)[ \t]+(?=@))?", re.I)
_ADDRESS_LEAD = re.compile(
    r"[\s,;:]*+(?P<verb>(?:(?:can|could|would|will) you[ \t]+)?(?:please[ \t]+)?(?:(?:ask|tell|have|get)\b[ \t]*+)?"
    r"(?:either[ \t]+)?)(?:\([ \t]*+)?",
    re.I,
)
_GROUP_ADDRESS = re.compile(_ADDRESS_LEAD.pattern + _AUDIENCE, re.I)
_VERB_OBJECT = re.compile(r"(?:about|for|if|whether|what|when|where|which|who|why|how)\b", re.I)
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
    # An exclusion names nobody on the roster or reads two ways, so a broadcast could reach the wrong agent.
    unresolved: bool = False
    alternatives: bool = False  # "@X or @Y" asks for one of them.


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    card: Card | None
    broadcast: bool
    bare: bool  # Written without an @. It can rule an agent out but never select one.


@lru_cache(maxsize=64)
def _name_pattern(names: tuple[str, ...]) -> re.Pattern[str]:
    """Match a name with an optional @, or any @word. Group n<i> is names[i]; the longest name wins."""
    spellings = [r"[\s_-]+".join(re.escape(part) for part in _NAME_SEPARATOR.split(name.strip())) for name in names]
    order = sorted(range(len(names)), key=lambda index: -len(names[index].strip()))
    known = "|".join([rf"(?P<n{index}>{spellings[index]})" for index in order] + list(_BROADCAST_NAMES))
    return re.compile(rf"(?<![\w@./+%\-])(?:(?P<at>@)?(?:{known})(?![\w@]|-\w|\.\w)|@[\w-]+)", re.I)


def _scan(text: str, cards: list[Card]) -> list[_Mention]:
    found = []
    for match in _name_pattern(tuple(card.name for card in cards)).finditer(text):
        everyone = match[0].lstrip("@").casefold() in _BROADCAST_NAMES
        bare = not match[0].startswith("@")
        card = cards[int(match.lastgroup[1:])] if match.lastgroup not in (None, "at") and not everyone else None
        if not bare or (card and not _POSSESSIVE.match(text, match.end())):
            found.append(_Mention(match.start(), match.end(), card, bool(match["at"]) and everyone, bare))
    return found


@dataclass(frozen=True)
class _Exclusion:
    start: int | None  # Where to cut the brief, or None to keep the owner's wording.
    negated_delivery: bool = False


def _exclusion(
    text: str, mention: _Mention, previous: _Mention | None, previous_excluded: bool, group: bool
) -> _Exclusion | None:
    """Read the words before a mention. Only an exclusion in the address itself is cut from the brief."""
    base = previous.end if previous else 0
    window = max(base, mention.start - 200)
    head = text[window : mention.start]
    if delivery := _NEGATED_DELIVERY.search(head):
        # "Do not use research" is a task, so a name without an @ needs a verb that addresses someone.
        addressed = not mention.bare or delivery["person"] or delivery["to"]
        return _Exclusion(None, negated_delivery=True) if addressed else None
    leaving = _LEAVE.search(head)
    if leaving and _OUT.match(text, mention.end) and not _NEGATED_CLAUSE.search(head[: leaving.start()]):
        return _Exclusion(None)
    match = _CUE.search(head)
    if match is None:
        return None
    before = text[base : window + match.start()]
    adjacent = previous is not None and not before.strip(" \t(")
    after_group = match["audience"] or (adjacent and previous.broadcast)
    if match["not"]:
        if _NOT_AN_EXCLUSION.search(head[: match.start("not")]):
            return None
    else:
        if match["but"] and not (after_group or (group and _is_listed(text, mention))):
            return None
        # "Do not ask anyone except @X" and "do not ask @all except @X" both select X.
        if previous_excluded if adjacent else _NEGATED_CLAUSE.search(head[: match.start()]):
            return None
    in_address = adjacent or (previous is None and _ADDRESS_LEAD.fullmatch(before) is not None)
    if mention.bare and not after_group:
        if not (_is_exact(text, mention) or _is_listed(text, mention)):
            return None
        if not (group or (match["not"] and in_address)):
            return None
    return _Exclusion(window + match.start() if in_address else None)


def _is_exact(text: str, mention: _Mention) -> bool:
    return mention.card is not None and text[mention.start : mention.end] == mention.card.name


def _is_listed(text: str, mention: _Mention) -> bool:
    return _LISTED.match(text, mention.end) is not None


def _joined(text: str, previous: _Mention, mention: _Mention) -> bool | None:
    """Whether a name continues the list before it. None means the text supports both readings."""
    join = _JOIN.fullmatch(text, previous.end, mention.start)
    if join is None or previous.broadcast or mention.broadcast:
        return False
    if not mention.bare:
        return True
    if not (join["comma"] or join["word"]):
        return False
    # "@all except @X, research the market" may name Research or start the task.
    return True if _is_listed(text, mention) or (join["word"] and _is_exact(text, mention)) else None


def _names_unknown(text: str, mention: _Mention, excluded: bool, following: int | None) -> bool:
    """Whether an exclusion next to this mention names somebody who is not on the roster."""
    if not excluded:
        ahead = _EXCEPT_AHEAD.match(text, mention.end) if mention.broadcast else None
        return ahead is not None and ahead.end() != following
    ahead = _JOIN.match(text, mention.end)
    listed = ahead and (ahead["comma"] or ahead["word"]) and _UNKNOWN_ITEM.match(text, ahead.end())
    return bool(listed) and ahead.end() != following


def mentions(text: str, cards: list[Card]) -> Recipients:
    found = _scan(text, cards)
    to_all = any(item.broadcast for item in found)
    group = to_all or _GROUP_ADDRESS.match(text) is not None
    selected: list[_Mention] = []
    excluded: list[_Mention] = []
    cuts: list[tuple[int, int, bool]] = []
    unresolved = False
    previous: _Mention | None = None
    current: _Exclusion | None = None
    for index, mention in enumerate(found):
        joined = _joined(text, previous, mention) if previous and current else False
        unresolved = unresolved or joined is None
        if not joined:
            exclusion = None
            # After a named recipient, a name without an @ is usually part of the task.
            in_task = mention.bare and selected and not to_all
            if not in_task or (_is_exact(text, mention) and _is_listed(text, mention)):
                exclusion = _exclusion(text, mention, previous, current is not None, group)
            if mention.bare and exclusion is None:
                lead = None if previous else _ADDRESS_LEAD.fullmatch(text, 0, mention.start)
                if lead and lead["verb"]:
                    previous = mention  # "Ask X, not Y" is an address even without an @.
                continue
            current = exclusion
        previous = mention
        known = mention.broadcast or mention.card is not None
        if current is None:
            if known:
                selected.append(mention)
        elif known or not current.negated_delivery:  # "do not mention @competitor" is part of the task.
            excluded.append(mention)
            if joined and cuts and current.start is not None:
                cuts.pop()
            if current.start is None or not known or _POSSESSIVE.match(text, mention.end):
                current = _Exclusion(None)
            else:
                cuts.append((current.start, mention.end, True))
        following = found[index + 1].start if index + 1 < len(found) else None
        unresolved = unresolved or _names_unknown(text, mention, current is not None, following)

    alternatives = False
    joined_from = [item.start for item in selected]
    for index, (first, second) in enumerate(pairwise(selected), 1):
        either = _ALTERNATIVE.fullmatch(text, first.end, second.start)
        if not either and not _JOIN.fullmatch(text, first.end, second.start):
            break
        alternatives = alternatives or either is not None
        joined_from[index] = first.end
    cuts += [(start, item.end, False) for start, item in zip(joined_from, selected, strict=True)]
    unresolved = unresolved or any(not item.card and not item.broadcast for item in excluded)
    ruled_out = frozenset(item.card.agent_id for item in excluded if item.card)
    targets = {item.card.agent_id: item.card for item in selected if item.card}
    return Recipients(
        targets=[card for agent_id, card in targets.items() if agent_id not in ruled_out],
        broadcast=any(item.broadcast for item in selected) and not any(item.broadcast for item in excluded),
        brief=_brief(text, sorted(cuts), alternatives),
        excluded=ruled_out,
        has_exclusions=bool(excluded) or unresolved,
        unresolved=unresolved,
        alternatives=alternatives,
    )


def _brief(text: str, cuts: list[tuple[int, int, bool]], alternatives: bool) -> str:
    if not alternatives and not any(exclusion for _, _, exclusion in cuts):
        return _cut(text, cuts)
    # "Ask @X, not @Y, to check this" addresses the Desk. The agent only needs "check this".
    base = 0
    for start, end, exclusion in cuts:
        lead = _ADDRESS_LEAD.fullmatch(text, base, start)
        if lead and lead["verb"]:
            brief = _cut(text, [(*lead.span("verb"), False), *cuts])
            return _cut(text, cuts) if _VERB_OBJECT.match(brief) else re.sub(r"^to\s+", "", brief, flags=re.I)
        if not lead or not exclusion:
            break
        base = end
    return _cut(text, cuts)


def _cut(text: str, cuts: list[tuple[int, int, bool]]) -> str:
    parts = []
    cursor = 0
    for start, end, exclusion in sorted(cuts):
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
    return "".join(parts).strip(" \t\r\n,:;-")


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
    decision = Decision(
        action="clarify",
        brief=to.brief,
        confidence=0.99,
        reason="mention",
        has_exclusions=to.has_exclusions or to.alternatives,
    )
    if not to.brief:
        return decision
    allowed = [card for card in cards if card.agent_id not in to.excluded]
    targets = to.targets
    if to.alternatives and (to.broadcast or len(targets) > 1):
        return decision.model_copy(
            update={"candidates": [Candidate(agent_id=card.agent_id, name=card.name, score=0.0) for card in targets]}
        )
    if to.broadcast:
        targets = [] if to.unresolved else [card for card in allowed if card.broadcast_eligible]
    elif len(targets) == 1:
        target = _target(targets[0], to.brief, "mention", 0.99)
        return target.model_copy(update={"has_exclusions": decision.has_exclusions})
    if targets:
        return decision.model_copy(update={"action": "delegate", "agent_ids": [card.agent_id for card in targets]})
    candidates = [item.candidate() for item in rank(to.brief, allowed)[:3]] if to.has_exclusions else []
    return decision.model_copy(update={"candidates": candidates})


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
    if suggest_broadcast and (request := _BROADCAST_REQUEST.search(text)) and not intent:
        negated = _NEGATED_DELIVERY.search(text[: request.start()]) is not None
        return Decision(
            action="clarify",
            brief=broadcast_brief(text),
            confidence=0.99,
            reason="keyword",
            candidates=[item.candidate() for item in rank(text, cards)[:3]],
            suggest_all_agents=not negated,
            has_exclusions=negated,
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
