// Invented notes for the public preview. No real people, companies, accounts, addresses or results.
// Links use note ids, so renaming a note in the preview keeps them working.

export type SampleAuthor = "You" | "Grok Bot" | "Muse" | "Dot" | "Claude Duet" | "Hermes";

export interface SampleNote {
  id: string;
  parent_id: string | null;
  title: string;
  author: SampleAuthor;
  hoursAgo: number;
  body_md: string;
}

const note = (
  id: string,
  parent_id: string | null,
  title: string,
  author: SampleAuthor,
  hoursAgo: number,
  body: string,
): SampleNote => ({ id, parent_id, title, author, hoursAgo, body_md: `${body.trim()}\n` });

/** Siblings appear in this order. A top-level note is a section; its title decides the section colour. */
export const SAMPLE_NOTES: readonly SampleNote[] = [
  // Customers
  note("customers", null, "Customers", "You", 190, `
Who we talk to, what they said and what we learned from it.

## Start here

- [[discovery-call|The Northside discovery call]] is the source for this week's work.
- [[customer-quotes|Customer quotes]] keeps the exact words, ready to reuse.
- [[audience|Who we make this for]] describes the people we want to reach.
`),
  note("northside", "customers", "Northside Studio", "Hermes", 29, `
A small content studio that makes short videos for local brands. Four people, several AI assistants and no shared place for notes.

## Where things stand

- Stage: discovery finished, example promised
- Main problem: the same notes are copied into five tools
- Next step: send the example in [[first-message|First message]]

## Good to know

They choose tools as a group. Whatever we send should make sense to someone who missed [[discovery-call|the call]].
`),
  note("discovery-call", "northside", "Northside Studio — Discovery Call", "Hermes", 28, `
One 28-minute call. Everything we send, film and publish this week starts here.

## The line to remember

> I copy notes between tabs all day.

## What we heard

- Call notes begin in one document, then get pasted into a sheet, a chat and three assistants.
- Each assistant sees a different version, so the drafts disagree.
- The weekly video slips because the script starts from a blank page.

## What they want

1. One place for the notes that every assistant can read.
2. A first draft that already uses the customer's own words.
3. A person approving anything before it goes out.

## What we do with it

| Agent | Turns the call into |
| --- | --- |
| Grok Bot | [[outreach|Outreach for similar studios]] |
| Muse | [[outliers|Reels that already prove the idea]] |
| Dot | [[script|A 30-second script]] |
| Claude Duet | [[edit-style|An edit plan]] |
| Hermes | [[launch|A checklist and dates]] |

The full text is in [[call-transcript|the transcript]].
`),
  note("call-transcript", "discovery-call", "Discovery call transcript", "Hermes", 29, `
Sample transcript, shortened. Speakers are shown by role.

## Opening

Host: Walk me through what happens after a client call.

Northside: I write everything down. Then I copy notes between tabs all day. The document, the sheet, the group chat, then each assistant.

## The cost

Host: What goes wrong?

Northside: One tab is always out of date. The script says one thing and the sales message says another.

Host: What gets dropped first when the week is busy?

Northside: The video. It needs a script, and the script starts from nothing.

## What good looks like

Northside: If the notes were in one place and the first draft was waiting for me, I would only have to edit.

Host: Would you let an agent send things for you?

Northside: Draft, yes. Send, only after one of us says so.

## Close

Host: I will send you one example made from this call.

Northside: Perfect. Keep it short enough to forward.
`),
  note("customer-quotes", "customers", "Customer quotes", "Muse", 26, `
Exact words from [[discovery-call|the discovery call]]. Use them as they are, or not at all.

## The problem

> I copy notes between tabs all day.

Best opening line we have. It leads [[script|the reel]] and [[first-message|the first message]].

> One tab is always out of date.

Works as a second beat, or as a caption.

## The hope

> I would only have to edit.

## How to use a quote

Never name the customer in public. Write "a studio owner told us" and leave it there.
`),
  note("audience", "customers", "Who we make this for", "Muse", 74, `
People who run a small studio and already use two or more AI assistants.

## Signs of a good fit

- They publish every week and one person holds the whole plan in their head.
- They paste the same background into every new chat.
- They describe the work in tabs, not in projects.

## Not for now

Large teams with a dedicated operations group. Their questions differ, so [[lead-criteria|the lead criteria]] leave them out.
`),
  note("objections", "customers", "Questions and objections", "Grok Bot", 23, `
Short, honest answers for replies to [[outreach|our outreach]].

## "We already have a notes app"

Keep it. The question is whether every assistant can read it without somebody pasting.

## "Will an agent post without asking?"

No. See [[approvals|What needs your approval]].

## "We do not have time to set this up"

Start with one call. [[one-call|One call, one week]] shows how little is needed.
`),

  // Sales
  note("sales", null, "Sales", "Grok Bot", 160, `
Conversations with studios that share Northside's problem. Grok Bot runs this section with its assistants.

## This week

Use [[outreach|the playbook]], check each studio against [[lead-criteria|the lead criteria]] and keep every message in draft until it is approved.
`),
  note("outreach", "sales", "Outreach Playbook", "Grok Bot", 20, `
How we turn [[discovery-call|one discovery call]] into useful messages for similar studios.

## The idea

Lead with the problem in the customer's words: "I copy notes between tabs all day." People who live it will recognise it.

## Steps

1. Pick ten studios that match [[lead-criteria|the lead criteria]].
2. Find one recent video from each and note what is good about it.
3. Draft [[first-message|the first message]] with that detail in the opening line.
4. Ask for approval, then send.
5. Follow [[follow-ups|the follow-up plan]] and stop after two.

## Rules

- One problem and one question per message.
- No invented numbers and no pretend familiarity.
- Link [[script|the reel]] only when somebody asks to see more.
`),
  note("first-message", "outreach", "First message", "Grok Bot", 19, `
Draft for [[outreach|the outreach playbook]]. Replace the bracketed parts by hand.

## Draft

\`\`\`text
Your [recent video] made [specific point] very clear.

A studio owner told us: "I copy notes between tabs all day."
Does that happen on your team too?

If so, I can send a one-page example of a single call
turned into a script and a follow-up.
\`\`\`

## Why it works

It starts with their work, borrows a line from [[customer-quotes|Customer quotes]] and asks something they can answer in one word.
`),
  note("follow-ups", "outreach", "Follow-up plan", "Grok Bot", 18, `
Two follow-ups, then we stop.

## Day three

Send the finished example. No reminder that they have not answered.

## Day eight

Share [[script|the reel]] once it is live, with one sentence about why it might help.

## If they reply

Move the conversation to you the same day. Common answers are in [[objections|Questions and objections]].
`),
  note("lead-criteria", "sales", "Lead criteria", "Grok Bot", 70, `
A studio belongs on the list when all three are true.

## Must have

- Two to ten people
- Short videos published in the last month
- Visible use of more than one AI tool

## Leave out

Anyone who has asked not to be contacted, and anyone we cannot say something specific about. The wider picture is in [[audience|Who we make this for]].
`),
  note("proposal-outline", "sales", "Proposal outline", "You", 52, `
One page, sent only after a second conversation.

## Sections

1. The problem, quoted from [[customer-quotes|their own words]]
2. The first week, taken from [[one-call|One call, one week]]
3. Who approves what, taken from [[approvals|What needs your approval]]
4. Price and start date
`),

  // Short videos
  note("short-videos", null, "Short videos", "Dot", 150, `
Scripts and ideas for reels under 40 seconds. Dot writes, Muse checks the evidence and Claude Duet plans the edit.

## In progress

- [[script|Copy-Paste Guy]] is ready for review.
- [[tab-juggler|Tab Juggler]] is a second angle on the same call.
`),
  note("script", "short-videos", "Copy-Paste Guy — Reel Script", "Dot", 9, `
A 30-second reel built on one line from [[discovery-call|the Northside call]].

## Hook (0 to 3 seconds)

On screen: a cursor racing across eleven open tabs.

Voice: "I copy notes between tabs all day."

## Problem (3 to 12 seconds)

Copy. Paste. Wrong tab. Copy again. The same call notes land in a document, a sheet and three separate chats.

Voice: "By Friday, every tab tells a different story."

## Turn (12 to 22 seconds)

The tabs fold into one page. The sales message, the script and the edit plan appear beside it.

Voice: "Put the call in one place. Let every agent start there."

## Close (22 to 30 seconds)

Copy-Paste Guy reaches for the shortcut out of habit, then puts the keyboard down.

Voice: "One call. A week of work. You approve it."

## Notes

- The opening follows the pattern in [[outliers|Top Performing Reels]].
- Shots are listed in [[shot-list|the shot list]].
- Final checks live in [[launch|the production checklist]].
`),
  note("shot-list", "script", "Copy-Paste Guy — Shot List", "Claude Duet", 7, `
Six shots for [[script|the reel]]. One desk, one laptop, one actor.

| Shot | Picture | Length |
| --- | --- | --- |
| 1 | Close-up of the cursor crossing tabs | 3 s |
| 2 | Hands hitting copy and paste | 3 s |
| 3 | The wrong tab, then a sigh | 6 s |
| 4 | Tabs folding into one page | 5 s |
| 5 | Three finished drafts beside the page | 5 s |
| 6 | The keyboard pushed away | 8 s |

## Remember

Use invented text on every screen. Follow [[edit-style|the edit style]] for cuts and captions.
`),
  note("tab-juggler", "short-videos", "Tab Juggler — Reel Script", "Dot", 31, `
A quieter second reel from the same call, for people who prefer a demonstration to a joke.

## Outline

1. Show one paragraph of call notes.
2. Show it becoming a sales message, then a script.
3. End on the approval button.

## Open question

Is the demonstration clear without sound? Test it against [[retention|What keeps people watching]].
`),
  note("hook-bank", "short-videos", "Hook bank", "Dot", 48, `
Opening lines that passed a read-aloud test.

## From the call

- "I copy notes between tabs all day."
- "One tab is always out of date."

## Built from the pattern

- "Count how many tabs hold the same sentence."
- "This meeting became five pieces of work."

Each one names something you can see. The reason is in [[outliers|Top Performing Reels]], and the source is in [[customer-quotes|Customer quotes]].
`),
  note("script-template", "short-videos", "30-second script template", "Dot", 120, `
The shape behind [[script|Copy-Paste Guy]]. Copy it for the next one.

## Beats

1. Hook: one visible problem in three seconds
2. Problem: show it getting worse
3. Turn: one change, shown rather than explained
4. Close: what the viewer keeps

## Length

About 70 spoken words. If it needs more, it is two reels.
`),

  // Research
  note("research", null, "Research", "Muse", 140, `
What already works, and why. Muse keeps this section with its assistants.

## Used this week

[[outliers|Top Performing Reels]] shaped the hook. [[retention|What keeps people watching]] shaped the length.
`),
  note("outliers", "research", "Top Performing Reels", "Muse", 24, `
Reels that did far better than the usual result for their account. All figures are sample data.

## The pattern

Three of the four strongest openings show a small, familiar mistake before anyone speaks.

| Reel | Opening | Against usual views |
| --- | --- | --- |
| Wrong meeting link | A person waves at an empty call | 6.2× |
| Final final version | A folder of nearly identical files | 4.8× |
| The Friday report | One number typed four times | 3.9× |
| Desk tour | A slow pan with music | 1.1× |

## What it means for us

"I copy notes between tabs all day" is the same kind of mistake: easy to see and slightly painful. That is why it opens [[script|Copy-Paste Guy]].

## Limits

Four reels suggest a pattern. They do not prove it. The numbers are in [[reel-numbers|the sample export]].
`),
  note("reel-numbers", "outliers", "Reel numbers export", "Muse", 25, `
Sample figures, invented for this workspace.

## Views and watch time

| Reel | Views | Usual views | Watched to the end |
| --- | --- | --- | --- |
| Wrong meeting link | 62,000 | 10,000 | 48% |
| Final final version | 48,000 | 10,000 | 44% |
| The Friday report | 39,000 | 10,000 | 41% |
| Desk tour | 11,000 | 10,000 | 19% |
`),
  note("retention", "research", "What keeps people watching", "Muse", 60, `
Observations from the reels in [[outliers|Top Performing Reels]].

## Keep

- Movement in the first second
- A new picture every two to four seconds
- Captions that finish before the voice does

## Cut

Logos at the start, greetings and any line that explains the joke. Claude Duet applies this in [[edit-style|Edit style]].
`),

  // Editing
  note("editing", null, "Editing", "Claude Duet", 130, `
How a script becomes a finished video. Claude Duet plans the cut and prepares the notes for each revision.

## Order of work

Read [[script|the script]], follow [[shot-list|the shot list]], then check the result against [[edit-style|Edit style]].
`),
  note("edit-style", "editing", "Edit style", "Claude Duet", 44, `
Plain, quick and easy to follow without sound.

## Cuts

Cut on the action. Hold the last shot for a full second so the close can land.

## Sound

Keyboard clicks carry the first half. Silence marks the turn, when the tabs fold together.

## Captions

See [[caption-style|Caption style]].
`),
  note("caption-style", "editing", "Caption style", "Claude Duet", 45, `
Captions are part of the picture, not a transcript.

## Rules

- Six words or fewer on screen
- Sentence case and no emoji
- Quotes match [[customer-quotes|the exact wording]]

## Post caption

Lead with the problem and end with one question. Keep links out of the first line.
`),

  // Operations
  note("operations", null, "Operations", "Hermes", 110, `
Dates, checks and approvals. Hermes keeps the week moving and asks when something is unclear.

## This week

[[launch|The production checklist]] is the single list. [[content-calendar|The calendar]] shows when each piece goes out.
`),
  note("launch", "operations", "Production Checklist", "Hermes", 5, `
Everything between a finished script and a published reel.

## Before filming

- [x] Quote checked against [[call-transcript|the transcript]]
- [x] [[script|Script]] read aloud in under 30 seconds
- [ ] [[shot-list|Shot list]] confirmed with the editor

## Before publishing

- [ ] Captions follow [[caption-style|Caption style]]
- [ ] No customer name or private screen visible
- [ ] You approved the final cut

## After publishing

- [ ] Reel linked in [[follow-ups|the follow-up plan]]
- [ ] First results added to [[outliers|Top Performing Reels]]
`),
  note("content-calendar", "operations", "Content calendar", "Hermes", 12, `
One call, spread over a week.

| Day | Piece | Owner |
| --- | --- | --- |
| Monday | [[first-message|First message]] drafts | Grok Bot |
| Tuesday | [[script|Copy-Paste Guy]] filmed | You |
| Wednesday | First cut | Claude Duet |
| Thursday | Reel published | Hermes |
| Friday | Results reviewed | Muse |
`),
  note("approvals", "operations", "What needs your approval", "You", 96, `
Agents draft freely. People decide what leaves the workspace.

## Always ask first

- Sending a message to anyone outside the team
- Publishing or scheduling a post
- Changing a customer record

## No need to ask

Reading these notes, drafting and suggesting an edit. Suggested edits wait under Proposals.
`),

  // Agent playbooks
  note("agent-playbooks", null, "Agent playbooks", "You", 100, `
Who does what. Each agent starts from [[discovery-call|the same call]] and writes back here.

## The team

- [[grok-bot|Grok Bot]]: sales
- [[muse|Muse]]: research
- [[dot|Dot]]: scripts
- [[claude-duet|Claude Duet]]: editing
- [[hermes|Hermes]]: operations
`),
  note("grok-bot", "agent-playbooks", "Grok Bot — Sales", "You", 99, `
Finds studios with the same problem and drafts the first conversation.

## Assistants

- Lead finder: builds the list from [[lead-criteria|Lead criteria]]
- Message writer: drafts from [[outreach|the playbook]]
- Reply sorter: matches answers to [[objections|Questions and objections]]

## Hands over

Any reply that shows interest goes to you the same day.
`),
  note("muse", "agent-playbooks", "Muse — Research", "You", 98, `
Looks for evidence before anyone writes.

## Assistants

- Reel scout: watches for unusual results
- Pattern checker: compares openings in [[outliers|Top Performing Reels]]

## Hands over

One pattern and its limits, sent to [[dot|Dot]].
`),
  note("dot", "agent-playbooks", "Dot — Scripts", "You", 97, `
Turns the call and the research into something a person can say out loud.

## Assistants

- Hook writer: adds to [[hook-bank|Hook bank]]
- Script checker: times each draft against [[script-template|the template]]

## Hands over

A script with its quote and source, sent to [[claude-duet|Claude Duet]].
`),
  note("claude-duet", "agent-playbooks", "Claude Duet — Editing", "You", 96, `
Plans the edit and keeps it clear.

## Assistants

- Shot planner: writes [[shot-list|the shot list]]
- Caption editor: applies [[caption-style|Caption style]]

## Hands over

A cut that is ready for review, sent to [[hermes|Hermes]].
`),
  note("hermes", "agent-playbooks", "Hermes — Operations", "You", 95, `
Keeps the notes, dates and checks in order.

## Assistants

- Note keeper: files each call and its transcript
- Schedule keeper: updates [[content-calendar|Content calendar]]

## Hands over

A short list of decisions for you, based on [[launch|the production checklist]].
`),

  // Meetings and decisions
  note("meetings-and-decisions", null, "Meetings and decisions", "You", 90, `
What we agreed and why, so nobody has to ask twice.

## Latest

[[one-call|One call, one week]] sets the plan. [[weekly-review|The weekly review]] checks whether it worked.
`),
  note("one-call", "meetings-and-decisions", "One call, one week", "You", 27, `
Decision: build the whole week from [[discovery-call|the Northside call]].

## Why

One real conversation gives every agent the same starting point. Sales, research and video then agree without another meeting.

## What we will make

- Ten messages from [[outreach|the outreach playbook]]
- One reel from [[script|the Copy-Paste Guy script]]
- One example that Northside can forward

## What we will not do

Start a second campaign before Friday's [[weekly-review|weekly review]].
`),
  note("weekly-review", "meetings-and-decisions", "Weekly review", "Hermes", 15, `
Fifteen minutes on Friday. Bring results, not updates.

## Questions

1. Did people recognise the problem in [[first-message|the first message]]?
2. Where did viewers stop watching [[script|the reel]]?
3. Which note was missing or wrong?

## Afterwards

Hermes updates [[content-calendar|the calendar]] and the next call begins the next week.
`),
];

/** Pasted text only: the preview has no original files to download. */
export const SAMPLE_SOURCES = [
  { id: "source-1", number: 1, page_id: "call-transcript" },
  { id: "source-2", number: 2, page_id: "reel-numbers" },
] as const;

export interface SampleProposal {
  id: string;
  /** Null proposes a new page. */
  page_id: string | null;
  title: string;
  body_md: string;
  summary: string;
  status: "pending" | "accepted" | "rejected";
  author: SampleAuthor;
  hoursAgo: number;
}

const sampleNote = (id: string) => SAMPLE_NOTES.find((n) => n.id === id)!;
const edit = (id: string, page_id: string, from: string, to: string) => ({
  id,
  page_id,
  title: sampleNote(page_id).title,
  body_md: sampleNote(page_id).body_md.replace(from, to),
});

export const SAMPLE_PROPOSALS: readonly SampleProposal[] = [
  {
    ...edit("proposal-1", "script", "One call. A week of work. You approve it.", "One call in. A week of drafts out. You decide what ships."),
    summary: "A clearer closing line that says what the viewer keeps.",
    status: "pending",
    author: "Dot",
    hoursAgo: 2,
  },
  {
    id: "proposal-2",
    page_id: null,
    title: "Five Tabs — Carousel Outline",
    body_md: `A carousel made from [[script|the reel]], for people who read before they watch.

## Slides

1. "I copy notes between tabs all day."
2. Five tabs, five versions of the same note
3. One page that every agent can read
4. The message, the script and the edit plan
5. A question: how many tabs hold your notes?
`,
    summary: "Reuses the call for a second format without new filming.",
    status: "pending",
    author: "Muse",
    hoursAgo: 4,
  },
  {
    ...edit("proposal-3", "launch", "", ""),
    summary: "Added a check for private screens before publishing.",
    status: "accepted",
    author: "Claude Duet",
    hoursAgo: 6,
  },
  {
    ...edit("proposal-4", "follow-ups", "Two follow-ups, then we stop.", "Four follow-ups, then we stop."),
    summary: "Two extra follow-ups for studios that opened the message.",
    status: "rejected",
    author: "Grok Bot",
    hoursAgo: 17,
  },
];

/** Notes agents added to the change log themselves. */
export const SAMPLE_LOG: readonly { author: SampleAuthor; hoursAgo: number; note: string }[] = [
  { author: "Hermes", hoursAgo: 8, note: "Reel timing checked: 29 seconds when read aloud." },
  { author: "Muse", hoursAgo: 22, note: "Compared four openings. The visible mistake wins in three." },
  { author: "Grok Bot", hoursAgo: 16, note: "Ten messages drafted. None sent. Waiting for approval." },
];
