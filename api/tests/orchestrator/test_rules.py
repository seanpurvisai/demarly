import pytest

from demarly.features.orchestrator.cards import Card
from demarly.features.orchestrator.rules import OpenHandoff, ThreadContext, answer_intent, decide, mentions


def card(name, capabilities="", *, status="ready"):
    return Card(name.casefold(), name, "", capabilities, "cloud", status, "mailbox")


def open_handoff(agent, state="working", *, question="", title="Task"):
    return OpenHandoff(f"ho-{agent.casefold()}", agent.casefold(), state, title, question)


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
    matches, broadcast, _ = mentions(text, [card("Prose"), card("Prose Editor"), card("All Hands")])
    assert [match.name for match in matches] == expected
    assert not broadcast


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


def test_a_directed_reply_goes_to_the_named_agents_open_question():
    cards = [card("Atlas"), card("Editor")]
    thread = ThreadContext(
        "Earlier work",
        "atlas",
        (
            open_handoff("Atlas", "needs_input", question="Which region?"),
            open_handoff("Editor", "needs_input", question="Which tone?"),
        ),
    )
    decision = decide("@Editor Use the short draft", thread, cards)
    assert (decision.action, decision.agent_name, decision.reason) == ("delegate", "Editor", "follow_up")
    assert decision.brief == "Use the short draft"
    assert decision.reply is False


def test_several_waiting_agents_ask_the_owner_to_pick():
    cards = [card("Atlas"), card("Editor")]
    thread = ThreadContext(
        "Earlier work",
        "atlas",
        (
            open_handoff("Atlas", "needs_input", question="Which region?"),
            open_handoff("Editor", "needs_input", question="Which tone?"),
        ),
    )
    decision = decide("Both are fine", thread, cards)
    assert (decision.action, decision.reason, decision.reply) == ("clarify", "follow_up", True)
    assert [item.name for item in decision.candidates] == ["Atlas", "Editor"]
    assert all(item.score is None for item in decision.candidates)


def test_several_open_handoffs_ask_which_one_gets_the_follow_up():
    cards = [card("Atlas"), card("Editor")]
    thread = ThreadContext(
        "Earlier work", "editor", (open_handoff("Editor"), open_handoff("Atlas", title="Report"))
    )
    decision = decide("Also add pricing", thread, cards)
    assert (decision.action, decision.reason, decision.reply) == ("clarify", "follow_up", True)
    assert [item.name for item in decision.candidates] == ["Editor", "Atlas"]


def test_the_only_waiting_agent_takes_priority_over_other_open_handoffs():
    cards = [card("Atlas"), card("Editor")]
    thread = ThreadContext(
        "Earlier work",
        "atlas",
        (open_handoff("Atlas"), open_handoff("Editor", "needs_input", question="Which tone?")),
    )
    decision = decide("Use the short draft", thread, cards)
    assert (decision.action, decision.agent_name, decision.reason) == ("delegate", "Editor", "follow_up")


@pytest.mark.parametrize("text", ["who's connected?", "what are the agents doing?", "/status", "/agents"])
def test_status_and_roster_lookups_leave_open_questions_open(text):
    cards = [card("Atlas"), card("Editor")]
    thread = ThreadContext(
        "Earlier work",
        "editor",
        (
            open_handoff("Editor", "needs_input", question="Which tone?"),
            open_handoff("Atlas", "needs_input", question="Which region?"),
        ),
    )
    decision = decide(text, thread, cards)
    assert decision.action == "answer"
    assert decision.agent_ids == [] and decision.agent_id is None
    assert decision.candidates == []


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
