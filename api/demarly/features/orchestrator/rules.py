import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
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
    rf"|(?P<except>{_EXCEPT})|(?P<but>but)|(?P<leave>leave))(?:[ \t]*+:)?\s+(?P<paren>\([ \t]*)?$",
    re.I,
)
# "Do not ask @X" and "don't send the draft to @X" name who must not get the work.
_NEGATED_DELIVERY = re.compile(
    r"\b(?:(?:do|does|should|must|can|will)[ \t]+not|cannot|(?:do|does|should|must|ca|wo)n['\u2019]?t|never)[ \t]+"
    r"(?:(?P<person>(?:ask|tell|message|notify|contact|ping|email|bother|include|involve|cc)[ \t]+)"
    r"|(?:(?:ask|tell|send|message|notify|include|involve|contact|cc|copy|assign|give|share|forward|route|delegate"
    r"|hand|use|email|mention)[ \t]+"
    r"(?P<to>(?:(?!(?:and|but|or|then|just|only|instead|without)\b)[\w'\u2019-]+[ \t]+){0,5}(?:to|with)[ \t]+)?))?$",
    re.I,
)
_OUT = re.compile(r"out\b", re.I)
_NOT_AN_EXCLUSION = re.compile(r"\b(?:why|if|whether or)[ \t]+$", re.I)
_NEGATED_CLAUSE = re.compile(r"(?:\b(?:not|no|never|nobody|none|cannot)\b|n['\u2019]t\b)[^.,;:!?\r\n]*$", re.I)
_JOIN = re.compile(
    r"\s*+(?P<comma>,\s*+)?(?P<word>(?:(?P<either>(?:and/)?or\b)|and\b|nor\b|&|/|\+)"
    r"\s*+(?:(?:to|with|for|either)\s+)?)?",
    re.I,
)
_ALTERNATIVE = re.compile(r"(?:[\w',\u2019-]+[ \t]+){0,3}")
_ADDRESS_GAP = re.compile(r"[ \t(]*+")
_LIST_END = re.compile(r"[ \t]*+(?:[,:;.!?)\r\n]|$|to\b)", re.I)
_EXCEPT_AHEAD = re.compile(rf"[ \t]*+(?:[,(][ \t]*+)?(?:(?:but|and)[ \t]+)?{_EXCEPT}[ \t]+(?=\w)", re.I)
_GROUP_EXCEPT = re.compile(
    rf"\b(?:except(?:ing)?|excluding|exclude|other than|apart from|aside from|{_AUDIENCE}[ \t]+but)"
    r"(?:\s+for)?(?:[ \t]*+:)?\s++(?=\w)",
    re.I,
)
_POSSIBLE_NAME = r"(?:the[ \t]+(?:[\w'\u2019-]+[ \t]+){0,2})?[\w'\u2019-]+"
_UNKNOWN_ITEM = re.compile(_POSSIBLE_NAME + r"(?=[ \t]*:|[ \t]+out\b)", re.I)
_GROUP_ITEM = re.compile(_POSSIBLE_NAME + r"(?=[ \t]*[:,]|[ \t]+(?:and|or|out|to)\b)", re.I)
_GROUP_TAIL = re.compile(_POSSIBLE_NAME + r"[.!?]?$", re.I)
_JOIN_SPACE = re.compile(r"\s*")
_POSSESSIVE = re.compile(r"['\u2019]s\b", re.I)
_MENTION_TAIL = re.compile(r"[ \t]*[:,;]?[ \t]*")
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
    r"|which agents|agents are|(?:is anyone|is [\w-]+) (?:currently )?(?:connected|online|offline|paused|working)"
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
_POLITE = re.compile(r"^(?:(?:please|(?:can|could|would) you)\s+){1,2}", re.I)
_AGENT_STATUS = re.compile(r"is (.+) (?:connected|online|offline|paused|working)", re.I)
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
    reply_choices: tuple[str, ...] = ()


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
    bare: bool  # A name without @ can exclude an agent or offer a choice, never assign work.


@lru_cache(maxsize=64)
def _name_pattern(names: tuple[str, ...]) -> re.Pattern[str]:
    """Match a name with an optional @, or any @word. Group n<i> is names[i]; the longest name wins."""
    spellings = [r"[\s_-]+".join(re.escape(part) for part in _NAME_SEPARATOR.split(name.strip())) for name in names]
    order = sorted(range(len(names)), key=lambda index: -len(names[index].strip()))
    known = "|".join([rf"(?P<n{index}>{spellings[index]})" for index in order] + list(_BROADCAST_NAMES))
    return re.compile(rf"(?<![\w@.%\-])(?:(?P<at>@)?(?:{known})(?![\w@]|-\w|\.\w)|@[\w-]+)", re.I)


def _scan(text: str, cards: list[Card]) -> list[_Mention]:
    found = []
    for match in _name_pattern(tuple(card.name for card in cards)).finditer(text):
        # Slash and plus join recipients only after a name. Keep paths and mail tags out.
        joined = match.start() > 0 and text[match.start() - 1] in "/+"
        if joined and (not found or not _JOIN_SPACE.fullmatch(text, found[-1].end, match.start() - 1)):
            continue
        everyone = match[0].lstrip("@").casefold() in _BROADCAST_NAMES
        # "Research/@Design" and "@Research /@Design/brief.md" can contain paths.
        # A path-like token can narrow an exclusion list but must never add a recipient.
        path = (
            joined
            and text[match.start() - 1] == "/"
            and found[-1].end < match.start() - 1
            and text.startswith(("/", "\\"), match.end())
        )
        bare = not match[0].startswith("@") or path or (joined and found[-1].bare)
        card = cards[int(match.lastgroup[1:])] if match.lastgroup not in (None, "at") and not everyone else None
        if not bare or (card and not _POSSESSIVE.match(text, match.end())):
            found.append(_Mention(match.start(), match.end(), card, not bare and everyone, bare))
    return found


def _name_lists(text: str, found: list[_Mention]) -> Iterator[tuple[list[_Mention], bool]]:
    """Group connected names before interpreting the cue. A bare task word needs an explicit join."""
    items: list[_Mention] = []
    alternative = False
    for index, item in enumerate(found):
        items.append(item)
        following = found[index + 1] if index + 1 < len(found) else None
        end = following.start if following else len(text)
        join = _JOIN.match(text, item.end, end)
        assert join is not None
        connected = join["comma"] or join["word"]
        # "or maybe @X" is a choice. "or not @X" starts a new exclusion.
        either = join["either"] and _ALTERNATIVE.fullmatch(text, join.end(), end)
        if following and either and not _CUE.search(text[max(item.end, end - 200) : end]):
            alternative = True
            continue
        # In "@A or @B, research the market", research starts the task even if an agent shares its name.
        if alternative and following and following.bare and join["comma"] and not join["word"]:
            yield items, alternative
            items, alternative = [], False
            continue
        if following and join.end() == end and not following.broadcast and (connected or not following.bare):
            continue
        # Keep a misspelled final name in the list so it cannot silently widen a broadcast.
        if connected and (unknown := _UNKNOWN_ITEM.match(text, join.end(), end)):
            items.append(_Mention(*unknown.span(), None, False, True))
            alternative |= bool(join["either"])
        yield items, alternative
        items, alternative = [], False


@dataclass(frozen=True)
class _Exclusion:
    cut: tuple[int, int] | None = None  # Only the address is removed. Keep instructions in the task.
    delivery: bool = False
    ambiguous: bool = False


def _plain_cue(head: str) -> str:
    """Ignore checkboxes and surrounding list markers in the short window before a name."""
    text = re.sub(r"\[[xX ]?\]", "", head)
    letters = list(re.finditer(r"[^\W_\d]", text))
    return text[letters[0].start() : letters[-1].end()] if letters else ""


def _skip_spaces(text: str, pos: int) -> int:
    while pos < len(text) and text[pos] in " \t":
        pos += 1
    return pos


def _closing_end(text: str, pos: int) -> int | None:
    pos = _skip_spaces(text, pos)
    return pos + 1 if text.startswith(")", pos) else None


def _exclusion(
    text: str, items: list[_Mention], previous: _Mention | None, negated: bool, addressed: bool, group: bool
) -> _Exclusion | None:
    first, last = items[0], items[-1]
    base = previous.end if previous else 0
    window = max(base, first.start - 200)
    head = text[window : first.start]
    if delivery := _NEGATED_DELIVERY.search(head):
        # "Do not use research" is a task. A bare name needs a verb that addresses someone.
        return _Exclusion(delivery=True) if not first.bare or delivery["person"] or delivery["to"] else None
    cue = _CUE.search(head)
    if not cue:
        if group or not first.bare:
            # Quotes, Markdown and list markers can separate a name from its cue. If a name
            # could belong to an exclusion list, ask before delivery and leave it off the card.
            plain = _plain_cue(head)
            if _CUE.search(plain + " ") or _NEGATED_DELIVERY.search(plain + " "):
                return _Exclusion(ambiguous=True)
            if negated and not first.broadcast and plain.casefold() in {"", "and", "or", "nor", "as well as"}:
                return _Exclusion(ambiguous=True)
        return None
    start = window + cue.start()
    adjacent = previous is not None and _ADDRESS_GAP.fullmatch(text, base, start) is not None
    address = adjacent or (previous is None and _ADDRESS_LEAD.fullmatch(text, 0, start) is not None)
    after_all = previous is not None and previous.broadcast and adjacent
    end = last.end
    if cue["not"]:
        if _NOT_AN_EXCLUSION.search(head[: cue.start("not")]):
            return None
    elif (negated and after_all) or _NEGATED_CLAUSE.search(head[: cue.start()]):
        return None  # "Do not ask anyone except @X" selects X.
    if cue["leave"]:
        word = _skip_spaces(text, end)
        if word == end or not (out := _OUT.match(text, word)):
            return None
        end = out.end()
    else:
        listed = _LIST_END.match(text, end)
        # Trailing "but X and Y." excludes both. "but X and Y should go first" excludes neither.
        if cue["but"] and not (after_all or cue["audience"] or (addressed and listed)):
            return None
        if first.bare and not ((adjacent and addressed) or (listed and (address or addressed))):
            # "Everyone except X today" may rule X out, so ask before a group message can reach X.
            opens_with_audience = previous is None and (
                cue["audience"] or (address and _GROUP_ADDRESS.match(text, last.end))
            )
            # A named recipient can also be withdrawn later in the same request.
            if group or opens_with_audience or (addressed and not cue["audience"]):
                return _Exclusion(ambiguous=True)
            return None
        # The final word might start the task: "@all except @X, research the market".
        if len(items) > 1 and last.bare and not listed:
            return _Exclusion(ambiguous=True)
    if cue["paren"] and (closing := _closing_end(text, end)) is not None:
        end = closing
    return _Exclusion((start, end) if address and not _POSSESSIVE.match(text, end) else None)


def mentions(text: str, cards: list[Card]) -> Recipients:
    found = _scan(text, cards)
    starts = {item.start for item in found}
    to_all = any(item.broadcast for item in found)
    request = _BROADCAST_REQUEST.search(text)
    # "Ask @X to summarize all agents' work" still addresses X alone.
    broad = to_all or bool(request and not any(not m.bare and m.start < request.start() for m in found))
    group = broad or _GROUP_ADDRESS.match(text) is not None
    targets: dict[str, Card] = {}
    broadcast = False
    excluded: list[_Mention] = []
    cuts: list[tuple[int, int, bool]] = []
    # The scanner only recognizes bare names on the roster. Do not let a misspelling
    # after an exclusion cue silently widen a group, even at the end of the task.
    unresolved = group and any(
        cue.end() not in starts and (broad or _GROUP_ITEM.match(text, cue.end()) or _GROUP_TAIL.match(text, cue.end()))
        for cue in _GROUP_EXCEPT.finditer(text)
    )
    alternatives = negated = False
    previous: _Mention | None = None
    for items, either in _name_lists(text, found):
        first, last = items[0], items[-1]
        addressed = group or (first.card is not None and first.card.agent_id in targets)
        exclusion = _exclusion(text, items, previous, negated, addressed, group)
        known = [item for item in items if item.card or item.broadcast]
        if exclusion:
            # "Do not mention @competitor" may be task content.
            excluded.extend(known if exclusion.delivery else items)
            missing = not exclusion.delivery and len(known) != len(items)
            if group and (join := _JOIN.match(text, last.end)) and join.end() not in starts:
                # A list join may precede an unknown name. A comma alone can also
                # start the task, so require another address boundary after it.
                if join["word"]:
                    missing |= text[join.end() : join.end() + 1].isalnum()
                elif join["comma"]:
                    missing |= bool(_GROUP_ITEM.match(text, join.end()))
            unresolved |= exclusion.ambiguous or (missing and group)
            if exclusion.cut and not missing:
                cuts.append((*exclusion.cut, True))
        else:
            explicit = [item for item in known if not item.bare]
            if not explicit:
                lead = None if previous else _ADDRESS_LEAD.fullmatch(text, 0, first.start)
                if lead and lead["verb"]:
                    previous = last  # "Ask X, not Y" can be an address without an @.
                continue
            if first.broadcast and (ahead := _EXCEPT_AHEAD.match(text, last.end)) and ahead.end() not in starts:
                unresolved = True
            choice = either and not (targets or broadcast)
            if choice:
                alternatives = True
                unresolved |= len(explicit) != len(items)
            # Preserve references in a broadcast's task, e.g. "but @X and @Y should go first".
            if not broadcast or first.broadcast:
                if choice or len(explicit) == len(items):
                    cuts.append((first.start, last.end, False))
                else:
                    cuts.extend((item.start, item.end, False) for item in explicit)
            recipients = known if choice else explicit
            targets.update((item.card.agent_id, item.card) for item in recipients if item.card)
            broadcast |= any(item.broadcast for item in recipients)
        previous, negated = last, exclusion is not None
    # Once a group exclusion is ambiguous, other names in its text may be part of
    # the same list (e.g. a bullet with a comment). Never suggest those people.
    if group and unresolved and excluded:
        excluded.extend(found)
    ruled_out = frozenset(item.card.agent_id for item in excluded if item.card)
    return Recipients(
        targets=[card for agent_id, card in targets.items() if agent_id not in ruled_out],
        broadcast=broadcast and not any(item.broadcast for item in excluded),
        brief=_brief(text, cuts, alternatives),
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
    for index, (start, end, exclusion) in enumerate(cuts):
        lead = _ADDRESS_LEAD.fullmatch(text, base, start)
        if lead and lead["verb"]:
            brief = _cut(text, [*cuts[:index], (*lead.span("verb"), False), *cuts[index:]])
            return _cut(text, cuts) if _VERB_OBJECT.match(brief) else re.sub(r"^to\s+", "", brief, flags=re.I)
        if not lead or not exclusion:
            break
        base = end
    return _cut(text, cuts)


def _cut(text: str, cuts: list[tuple[int, int, bool]]) -> str:
    parts = []
    cursor = 0
    for start, end, exclusion in cuts:
        kept = text[cursor : max(cursor, start)].rstrip(" \t")
        if exclusion and kept.endswith("(") and (closing := _closing_end(text, end)) is not None:
            kept = kept[:-1].rstrip(" \t")
            end = closing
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
        return "Say what you know" + text[match.end() :]
    if (match := _BROADCAST_ASK.match(text)) and (brief := text[match.end() :].strip()):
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


def _direct_lookup(text: str, kind: AnswerKind, cards: list[Card]) -> bool:
    """While work is open, require a clear Desk request before taking a reply away from an agent."""
    query = _POLITE.sub("", text).replace("\u2019", "'").rstrip(" ?.!")
    query = re.sub(r"\bcurrently\s+| (?:right now|currently|today)$", "", query, flags=re.I)
    if kind == "agents":
        if match := _AGENT_STATUS.fullmatch(query):
            subject = _NAME_SEPARATOR.sub(" ", match[1].casefold())
            return subject == "anyone" or any(_NAME_SEPARATOR.sub(" ", c.name.casefold()) == subject for c in cards)
        return bool(
            _ROSTER.fullmatch(query)
            or re.fullmatch(r"(?:who(?:'s| is) on|(?:show|list)(?: me)?) (?:the|our) roster", query, re.I)
            or re.fullmatch(r"which agents are (?:connected|online|offline|paused|working|available)", query, re.I)
        )
    if kind == "status":
        if _STATUS.fullmatch(query):
            return True
        query = re.sub(
            r"^(?:show|list|do (?:i|we) have|what(?:'s| is| are)) (?:me )?(?:(?:my|the|our|any) )?",
            "",
            query,
            flags=re.I,
        )
        return bool(_STATUS.fullmatch(query))
    # A request to act on a lookup, such as "check the wiki and use that", is still a reply.
    return bool(
        re.match(
            r"^(?:look up|find|search|check|show|pull up|do we have|what(?:'s| is| does| do)|where is)\b", query, re.I
        )
        and not re.search(
            r"[,;]|\b(?:and|then)\s+(?:use|send|do|apply|write|tell|pick|choose|update|proceed|continue)\b", query, re.I
        )
    )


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
    if (to.unresolved and targets) or (to.alternatives and (to.broadcast or len(targets) > 1)):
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


def fixed_decision(text: str, thread: ThreadContext, cards: list[Card]) -> Decision | None:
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
    replying = bool(thread.open_handoff_agent_id or thread.reply_choices)
    # In an open thread "for all agents" can describe the task. Only an explicit request to
    # contact them should replace the pending reply with a broadcast suggestion.
    request = _BROADCAST_REQUEST.search(text)
    negated = bool(request and _NEGATED_DELIVERY.search(text[: request.start()]))
    if request and not intent and (not replying or _BROADCAST_ASK.match(text) or _BROADCAST_MESSAGE.match(text)):
        return Decision(
            action="clarify",
            brief=broadcast_brief(text),
            confidence=0.99,
            reason="keyword",
            candidates=[item.candidate() for item in rank(text, cards)[:3]],
            suggest_all_agents=not negated,
            has_exclusions=negated,
        )
    if intent and (not replying or _direct_lookup(text, intent[0], cards)):
        return Decision(action="answer", brief=text, confidence=0.9, reason="command")
    if thread.reply_choices:
        return Decision(
            action="clarify",
            brief=text,
            confidence=0.0,
            reason="follow_up",
            candidates=[
                Candidate(agent_id=card.agent_id, name=card.name, score=0)
                for card in cards
                if card.agent_id in thread.reply_choices
            ],
        )
    if thread.open_handoff_agent_id:
        for card in cards:
            if card.agent_id == thread.open_handoff_agent_id:
                return _target(card, text, "follow_up", 0.95)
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
    if fixed := fixed_decision(text, thread, cards):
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
