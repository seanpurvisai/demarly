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
        ("@dot (not @grok\t ) call foo()", ["Dot"], "call foo()"),
        ("@dot, @hermes, but not @grok: compare notes", ["Dot", "Hermes"], "compare notes"),
        ("not @grok but @dot: fix it", ["Dot"], "fix it"),
        ("Not @all, just @dot: fix it", ["Dot"], "fix it"),
        ("@grok @dot check this, not @grok", ["Dot"], "check this, not @grok"),
        ("@all except @grok: report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@everyone but @grok and @Prose Editor, report", ["Dot", "Hermes"], "report"),
        ("Except @grok, @all report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@all except Grok and @dot: report", ["Hermes", "Prose Editor"], "report"),
        ("@all except @grok and Hermes: report", ["Dot", "Prose Editor"], "report"),
        ("@all except @grok, hermes, and Prose Editor: report", ["Dot"], "report"),
        ("@all (except Grok, @hermes): report", ["Dot", "Prose Editor"], "report"),
        ("@all except (Grok, @hermes\t): report", ["Dot", "Prose Editor"], "report"),
        ("@all, leave @grok \tOUT: report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@all report, but @grok.", ["Dot", "Hermes", "Prose Editor"], "report, but @grok."),
        ("@all report but leave Grok out", ["Dot", "Hermes", "Prose Editor"], "report but leave Grok out"),
        ("@all report, except Grok and @hermes.", ["Dot", "Prose Editor"], "report, except Grok and @hermes."),
        ("@all, no @grok: report", ["Dot", "Hermes", "Prose Editor"], "report"),
        ("@dot and @hermes, not Grok: compare notes", ["Dot", "Hermes"], "compare notes"),
        ("@dot and @grok, not grok: report", ["Dot"], "report"),
        ("@dot @Grok @hermes, not gROK and HERMES: report", ["Dot"], "report"),
        ("@all report but leave Grok and Hermes out", ["Dot", "Prose Editor"], "report but leave Grok and Hermes out"),
        ("@all don't include grok and Hermes", ["Dot", "Prose Editor"], "don't include grok and Hermes"),
        ("@all, leave @grok, hermes and Prose Editor out: report", ["Dot"], "report"),
        ("@all report, but @grok and @hermes.", ["Dot", "Prose Editor"], "report, but @grok and @hermes."),
        ("@all except @grok, leave Hermes out: report", ["Dot", "Prose Editor"], "report"),
        ("@dot or @grok, not @grok: move my 3pm", ["Dot"], "move my 3pm"),
        # Only a routing verb before the address goes. The task keeps its own verb.
        ("@dot, not @grok: tell Sam to cancel", ["Dot"], "tell Sam to cancel"),
        ("ask @dot, not @grok: ask Sam to call me", ["Dot"], "ask Sam to call me"),
        ("Could you ask @dot, not @grok, to tell Sam?", ["Dot"], "tell Sam?"),
        ("Not @grok, ask @dot to get the file", ["Dot"], "get the file"),
        ("@all except @grok: ask Sam for notes", ["Dot", "Hermes", "Prose Editor"], "ask Sam for notes"),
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
        ("@dot write a welcome note for all agents except interns.", ["Dot"]),
        ("Ask @Dot to document how every agent handles errors except timeouts.", ["Dot"]),
        ("@dot @grok not the title, only the body", ["Dot", "Grok"]),
        ("Not only @dot but also @grok: check this", ["Dot", "Grok"]),
        ("@dot don't forget to ask @grok", ["Dot", "Grok"]),
        ("Do not ask anyone except @grok to check", ["Grok"]),
        ("why not @grok? check this", ["Grok"]),
        ("@all not urgent: report", ROSTER),
        ("@all don't skip @grok: report", ROSTER),
        ("@all don't leave Grok out", ROSTER),
        ("@all do not mention @competitor in the report", ROSTER),
        ("@dot and @grok: compare notes", ["Dot", "Grok"]),
        ("@dot fix this or that with @grok", ["Dot", "Grok"]),
        ("@grok tell everyone except Grok users", ["Grok"]),
        ("Ask no one except @grok to check", ["Grok"]),
    ],
)
def test_task_negations_keep_every_recipient(text, expected):
    result = decide(text, ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert result.action == "delegate" and not result.has_exclusions
    assert (result.agent_ids or [result.agent_id]) == [name.casefold() for name in expected]


@pytest.mark.parametrize(
    "task",
    [
        "report but @grok and @hermes should go first",
        "report but Grok and Hermes should go first",
        "report but leave @grok and Hermes alone",
        "report and don't leave Grok and @hermes out",
    ],
)
def test_broadcast_preserves_instructions_about_a_list(task):
    result = decide(f"@all {task}", ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert result.action == "delegate" and not result.has_exclusions
    assert result.agent_ids == [name.casefold() for name in ROSTER]
    assert result.brief == task


@pytest.mark.parametrize(
    "text",
    [
        "Not @grok: move my 3pm",
        "Do not ask @grok to move my 3pm",
        "Ask everyone except @grok to move my 3pm",
        "Ask all agents except Grok to move my 3pm",
        "@missing not @grok: move my 3pm",
        "Ask everyone except Grok to report",
        "Can you ask everybody but grok to report?",
        "Ask everyone, but not Grok, to report",
        "Ask everyone to report, except Grok",
        "Do not ask Grok to move my 3pm",
        "Not Grok: move my 3pm",
        "Ask Dot, not Grok, to move my 3pm",
    ],
)
def test_only_exclusions_ask_without_offering_the_excluded_agent(text):
    # Neither the open handoff nor a single remaining agent is a clear intended recipient.
    for names in (ROSTER, ["Dot", "Grok"]):
        for open_handoff in ("dot", "grok"):
            cards = [card(name, link="active") for name in names]
            result = decide(text, ThreadContext(open_handoff_agent_id=open_handoff), cards)
            assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
            assert result.candidates and "Grok" not in [item.name for item in result.candidates]


@pytest.mark.parametrize(
    "text",
    [
        "Everyone except Sam is coming, book the table",
        "Do not ask anyone except Hermes to check",
        "Compare it with Claude, not Grok",
        "Skip research and go to drafting",
        "Never use research from 2010",
        "Ask everyone except Grok's team to report",
    ],
)
def test_ordinary_follow_ups_continue(text):
    result = decide(text, ThreadContext(open_handoff_agent_id="grok"), [card(name) for name in [*ROSTER, "Research"]])
    assert (result.action, result.agent_name, result.reason, result.brief) == ("delegate", "Grok", "follow_up", text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ask @dot or @hermes, not @grok: move my 3pm", ["Dot", "Hermes"]),
        ("@dot or hermes: move my 3pm", ["Dot", "Hermes"]),
        ("@dot or @missing: move my 3pm", ["Dot"]),
        ("@dot or @all: move my 3pm", ["Dot"]),
        ("ask either @dot or @hermes to move my 3pm", ["Dot", "Hermes"]),
        ("Not @grok, ask @dot or maybe @hermes: move my 3pm", ["Dot", "Hermes"]),
        ("@dot, @hermes or @grok: move my 3pm", ["Dot", "Hermes", "Grok"]),
    ],
)
def test_alternative_recipients_ask_which_one(text, expected):
    result = decide(text, ThreadContext(open_handoff_agent_id="grok"), [card(name, link="active") for name in ROSTER])
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    assert [item.name for item in result.candidates] == expected and result.brief == "move my 3pm"


@pytest.mark.parametrize(
    "names", [
        "@Research/@Design",
        "@Research /@Design",
        "@Research+@Design",
        "@Research +@Design",
        "@Research+ @Design",
        "Research/@Design",
        "@Research,\n@Design",
        "@Research and\n@Design",
        "@Research\nand @Design",
        "(@Research and @Design)",
        "(Research, Design)",
    ]
)
def test_excluded_list_boundaries(names):
    cards = [card(name, link="active") for name in ("Research", "Design", "Forge", "Scout")]
    result = decide(f"@all except {names}: report one fact", ThreadContext(), cards)
    assert result.agent_ids == ["forge", "scout"] and result.brief == "report one fact"


def test_multiline_exclusions_after_a_colon():
    cards = [card(name, link="active") for name in ("Research", "Design", "Forge", "Scout")]
    result = decide("@all except:\n@Research, @Design\n\nReport one fact", ThreadContext(), cards)
    assert result.agent_ids == ["forge", "scout"] and result.brief == "Report one fact"


@pytest.mark.parametrize("names", ["@Research /@Design", "@Research/@Design", "@Research / @Design"])
def test_slash_between_named_recipients(names):
    cards = [card(name, link="active") for name in ("Research", "Design", "Forge")]
    result = decide(f"{names} please summarize", ThreadContext(), cards)
    assert result.agent_ids == ["research", "design"] and result.brief == "please summarize"
    assert [c.name for c in mentions(names, cards).targets] == ["Research", "Design"]


def test_bare_task_verb_after_alternatives_and_paths_are_not_recipients():
    cards = [card(name, link="active") for name in ("Grok", "Hermes", "Research")]
    result = decide("@Grok or @Hermes, research the market", ThreadContext(), cards)
    assert result.action == "clarify" and not result.suggest_all_agents
    assert [item.name for item in result.candidates] == ["Grok", "Hermes"]
    assert result.brief == "research the market"
    path = decide("@Grok check docs/@Hermes and /@Research", ThreadContext(), cards)
    assert path.agent_id == "grok" and path.brief == "check docs/@Hermes and /@Research"
    for path in ("/@Research/brief.md", r"/@Research\brief.md", "/@Research/@Hermes/notes", "/@all/notes"):
        result = decide(f"@Grok {path} needs a summary", ThreadContext(), cards)
        assert result.agent_id == "grok" and result.brief == f"{path} needs a summary"
    text = "Check Research/@Hermes for typos"
    paths = mentions(text, cards)
    assert not paths.targets and not paths.broadcast and paths.brief == text


def test_quoted_exclusion_in_named_address_does_not_assign_two_people():
    cards = [card(name, link="active") for name in ("Research", "Design")]
    result = decide('Ask @Research, not "@Design", to check the timetable', ThreadContext(), cards)
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    assert [c.name for c in result.candidates] == ["Research"]


def test_bare_task_verb_after_an_address_is_not_cut():
    result = decide("@dot not research the market, just write", ThreadContext(), [card("Dot"), card("Research")])
    assert result.agent_name == "Dot" and not result.has_exclusions
    assert result.brief == "not research the market, just write"


def test_unclear_end_of_a_named_exclusion_list_also_asks():
    cards = [card(name, link="active") for name in ["Dot", "Grok", "Research"]]
    result = decide("@dot and @grok, not grok, research the market", ThreadContext(), cards)
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    assert [item.name for item in result.candidates] == ["Dot"]


@pytest.mark.parametrize(
    "address",
    [
        "except:\n- @Research\n- @Design",
        "except:\n- [x] @Research\n- [x] @Design",
        "except:\n- [ ] @Research\n- [ ] @Design",
        "except:\n- @Research (offline)\n- @Design",
        "except:\n- @Research (lead)\n- @Design (also busy)",
        "except:\n* @Research\n* @Design",
        "except:\n1. @Research\n2. @Design",
        "except:\n10. [x] @Research\n11. [ ] @Design",
        'except "@Research", "@Design"',
        "except **@Research** and **@Design**",
        "except \x60@Research\x60 or \x60@Design\x60",
        "except @Research; @Design",
        "except @Research as well as @Design",
        "report one fact. Do not include: @Research and @Design",
        "report one fact. Do not ask:\n@Research, @Design",
    ],
)
def test_formatted_exclusions_favor_confirmation(address):
    cards = [card(name, link="active") for name in ("Research", "Design", "Forge", "Scout")]
    result = decide(f"@all {address}\n\nReport one fact", ThreadContext(), cards)
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    assert {c.name for c in result.candidates} == {"Forge", "Scout"}


@pytest.mark.parametrize(
    "text",
    [
        "@all report, but not Grok this time",
        "@all report except Grok today",
        "@Dot @Grok report, not Grok today",
        "@all report without Grok and Hermes this week",
        "everyone except Grok should report",
        "all agents except Grok should report",
        "Can everyone except Grok report?",
        "everyone but Grok should report",
        "The team, but not Grok, should report",
        "Ask all agents to report, but not Grok this time",
        "Except Grok today, @all report",
        "Except Grok everyone should report",
    ],
)
def test_group_exclusion_with_unclear_trailing_text_asks(text):
    cards = [card(name, link="active") for name in ROSTER]
    result = decide(text, ThreadContext(open_handoff_agent_id="grok"), cards)
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    offered = [item.name for item in result.candidates]
    assert offered and "Grok" not in offered
    if "Hermes" in text:
        assert "Hermes" not in offered


def test_negated_group_request_never_suggests_everyone():
    result = decide("Do not ask all agents to report", ThreadContext(), [card(name, link="active") for name in ROSTER])
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents


def test_unrecognized_trailing_exclusion_overrides_an_open_handoff():
    cards = [card(name, link="active") for name in ("Design", "Research")]
    result = decide("Ask everyone to report, except Desgin.", ThreadContext(open_handoff_agent_id="design"), cards)
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents


@pytest.mark.parametrize(
    "text",
    [
        "@all except @grk: report",
        "@all except the new one: report",
        "@all except @grok and Hermez: report",
        "@all except @grok or Hermez: report",
        "@all report but leave Grok and Hermez out",
        # Research may be a second excluded agent or the first word of the task.
        "@all except @grok, research the market",
    ],
)
def test_broadcast_with_an_unclear_exclusion_asks(text):
    result = decide(text, ThreadContext(), [card(name, link="active") for name in [*ROSTER, "Research"]])
    assert result.action == "clarify" and result.has_exclusions and not result.suggest_all_agents
    if "grok" in text.casefold():
        assert "grok" not in [item.agent_id for item in result.candidates]


@pytest.mark.parametrize(
    "text",
    [
        "@all" + " " * 19_000 + "x",
        "@dot not @grok" + " " * 19_000 + "x",
        ", not @grok" * 1800,
        "dot " * 4900,
        "@all leave " + "Grok, " * 3000 + "Hermes out: report",
    ],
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
