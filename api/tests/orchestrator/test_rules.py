import pytest

from demarly.features.orchestrator.cards import Card
from demarly.features.orchestrator.rules import ThreadContext, answer_intent, decide, mentions


def card(name, capabilities="", *, status="ready"):
    return Card(name.casefold(), name, "", capabilities, "cloud", status, "mailbox")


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
