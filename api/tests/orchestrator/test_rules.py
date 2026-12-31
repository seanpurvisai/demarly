from time import perf_counter

import pytest

from demarly.features.orchestrator.cards import Card
from demarly.features.orchestrator.rules import ThreadContext, answer_intent, decide, mentions


def card(name, capabilities="", *, status="ready", link=None):
    return Card(name.casefold(), name, "", capabilities, "cloud", status, "mailbox", link_status=link)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("@PROSE-EDITOR: fix punctuation", ["Prose Editor"]),
        ("Please hand this to @Prose   Editor.", ["Prose Editor"]),
        ("(@prose_editor) help", ["Prose Editor"]),
        ("@Prose, then @Prose-Editor", ["Prose", "Prose Editor"]),
        ("@All Hands check this", ["All Hands"]),
        ("@Prose-Editors", []),
        ("@prose_2", []),
        ("Email someone@Prose", []),
        ("@prose.example", []),
        ("@@Prose", []),
    ],
)
def test_mentions(text, expected):
    to = mentions(text, [card("Prose"), card("Prose Editor"), card("All Hands")])
    assert [target.name for target in to.targets] == expected
    assert not to.broadcast and not to.has_exclusions


ROSTER = ["Dot", "Grok", "Hermes", "Prose Editor"]


@pytest.mark.parametrize(
    ("text", "expected", "brief"),
    [
        ("ask @dot not @grok: move my 3pm", ["Dot"], "move my 3pm"),
        ("Ask @Dot, not @Grok, to check the timetable", ["Dot"], "check the timetable"),
        ("ask @dot not @grok about the plan", ["Dot"], "ask about the plan"),
        ("@dot (not @grok or @prose-editor) call foo()", ["Dot"], "call foo()"),
        ("@dot, @hermes, but not @grok: compare notes", ["Dot", "Hermes"], "compare notes"),
        ("not @grok but @dot: fix it", ["Dot"], "fix it"),
        ("Not @all, just @dot: fix it", ["Dot"], "fix it"),
        ("@grok @dot check this, not @grok", ["Dot"], "check this, not @grok"),
        ("@all except @grok: report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@everyone but @grok and @Prose Editor, report", ["Dot", "Hermes"], "report"),
        ("Except @grok, @all report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@all except Grok and @dot: report", ["Hermes", "Prose Editor"], "report"),
        # Outside the address, the owner's wording is part of the task and stays in the brief.
        ("@dot invite the team except @grok.", ["Dot"], "invite the team except @grok."),
        ("@dot use mine, not @grok's draft", ["Dot"], "use mine, not @grok's draft"),
        ("@dot do not send the report to @grok", ["Dot"], "do not send the report to @grok"),
        ("@all report. Don\u2019t ask @grok.", ["Dot", "Hermes", "Prose Editor"], "report. Don\u2019t ask @grok."),
        ("@dot not @missing: move my 3pm", ["Dot"], "not @missing: move my 3pm"),
    ],
)
def test_exclusions(text, expected, brief):
    cards = [card(name, link="active") for name in ROSTER]
    result = decide(text, ThreadContext(open_handoff_agent_id="grok"), cards)
    assert result.action == "delegate" and result.has_exclusions
    assert (result.agent_ids or [result.agent_id]) == [name.casefold() for name in expected]
    assert result.brief == brief


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("@dot do not publish it", ["Dot"]),
        ("@dot @grok not the title, only the body", ["Dot", "Grok"]),
        ("Not only @dot but also @grok: check this", ["Dot", "Grok"]),
        ("@dot don't forget to ask @grok", ["Dot", "Grok"]),
        ("Do not ask anyone except @grok to check", ["Grok"]),
        ("why not @grok? check this", ["Grok"]),
        ("@all not urgent: report", ROSTER),
        ("@all don't skip @grok: report", ROSTER),
        ("@all do not mention @competitor in the report", ROSTER),
    ],
)
def test_task_negations_keep_every_recipient(text, expected):
    result = decide(text, ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert result.action == "delegate" and not result.has_exclusions
    assert (result.agent_ids or [result.agent_id]) == [name.casefold() for name in expected]


@pytest.mark.parametrize(
    "text",
    [
        "Not @grok: move my 3pm",
        "Do not ask @grok to move my 3pm",
        "Ask everyone except @grok to move my 3pm",
        "Ask all agents except Grok to move my 3pm",
        "@missing not @grok: move my 3pm",
    ],
)
def test_only_exclusions_ask_without_offering_the_excluded_agent(text):
    # Neither the open handoff nor a single remaining agent is a clear intended recipient.
    for names in (ROSTER, ["Dot", "Grok"]):
        cards = [card(name, link="active") for name in names]
        result = decide(text, ThreadContext(open_handoff_agent_id="dot"), cards)
        assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
        assert result.candidates and "Grok" not in [item.name for item in result.candidates]


@pytest.mark.parametrize("text", ["@all except @grk: report", "@all except the new one: report"])
def test_broadcast_with_an_unknown_exclusion_asks(text):
    result = decide(text, ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert result.action == "clarify" and result.has_exclusions


@pytest.mark.parametrize(
    "text", ["@all" + " " * 19_000 + "x", "@dot not @grok" + " " * 19_000 + "x", ", not @grok" * 1800]
)
def test_long_messages_parse_quickly(text):
    started = perf_counter()
    decide(text, ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert perf_counter() - started < 2


def test_precedence_and_preserving_brief():
    cards = [card("Prose Editor"), card("Hermes")]
    thread = ThreadContext("Earlier work", "hermes")
    result = decide("@Prose-Editor: use the short draft\nDo not publish it", thread, cards)
    assert (result.action, result.agent_name, result.reason) == ("delegate", "Prose Editor", "mention")
    assert result.brief == "use the short draft\nDo not publish it"
    result = decide("Use the short draft", thread, cards)
    assert (result.action, result.agent_name, result.reason) == ("delegate", "Hermes", "follow_up")
    result = decide("/agents", thread, cards[:1])
    assert (result.action, result.reason) == ("answer", "command")
    result = decide("Use the short draft", ThreadContext(), cards[:1])
    assert (result.action, result.agent_name, result.reason) == ("delegate", "Prose Editor", "single_agent")
    result = decide("@Missing use the short draft", ThreadContext(), cards[:1])
    assert (result.action, result.reason) == ("clarify", "mention")


@pytest.mark.parametrize("status", ["paused", "offline"])
def test_unavailable_target_requires_choice(status):
    cards = [card("Hermes", status=status), card("Prose")]
    for text, thread in [
        ("@Hermes restart the database", ThreadContext()),
        ("Try it again", ThreadContext(open_handoff_agent_id="hermes")),
    ]:
        decision = decide(text, thread, cards)
        assert decision.action == "clarify"
        assert [item.name for item in decision.candidates] == ["Hermes"]
        assert decision.agent_id is None


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("/status", ("status", "")),
        ("/AGENTS", ("agents", "")),
        ("/ask kb refund policy", ("kb", "refund policy")),
        ("/kb refund policy", ("kb", "refund policy")),
        ("look up the deploy checklist in the kb", ("kb", "the deploy checklist")),
        ("search the knowledge base for the refund policy", ("kb", "the refund policy")),
        ("who's connected", ("agents", "")),
        ("revise the knowledge base", None),
        ("/status-page", None),
    ],
)
def test_answer_intents(message, intent):
    assert answer_intent(message) == intent


def test_idf_keyword_rank_and_ties():
    cards = [
        card("Atlas", "Docker daemon and infrastructure monitoring."),
        card("Prose", "Newsletter copy. Does not maintain Docker daemons."),
    ]
    result = decide("Docker daemon", ThreadContext(), cards)
    assert (result.action, result.agent_name, result.reason) == ("delegate", "Atlas", "keyword")
    result = decide("Whatever makes sense", ThreadContext(), cards)
    assert result.action == "clarify"
    assert [item.name for item in result.candidates] == ["Atlas", "Prose"]
    tied = [*cards, card("Infra", "Docker daemon and infrastructure monitoring.")]
    result = decide("Docker daemon", ThreadContext(), tied)
    assert result.action == "clarify"
    assert result.candidates[0].score == result.candidates[1].score
