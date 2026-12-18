"""Knowledge base content for the sample workspace. Fieldnote and everyone in it are fictional.

Each section is (title, body, children). Bodies link to each other with [[Title]] so the
knowledge graph has real edges; shared vocabulary adds the "related" edges.
"""

KB = [
    ("Company", """# Company

Fieldnote makes scheduling and dispatch software for field service teams: HVAC, plumbing,
electrical and appliance repair shops with 5 to 80 technicians.

Start here:

- [[Mission and positioning]]: why we exist and how we describe ourselves.
- [[Team directory]]: who owns what, including the agents.
- [[Operating cadence]]: the weekly and quarterly rhythm.
- [[Q1 2027 OKRs]]: what we are measured on this quarter.
""", [
        ("Mission and positioning", """# Mission and positioning

## Mission

Give every field technician a calm day: the right job, the right parts, the right address, in the
right order. Dispatchers should spend their time on customers, not on a whiteboard.

## Positioning statement

For owner-operated field service companies that outgrew the whiteboard and the group text,
Fieldnote is the dispatch board that plans the day for you. Unlike [[Crewboard]] it is live in an
afternoon, and unlike [[Jobwise]] it actually optimizes routes and technician skills.

## Proof points

- Median customer goes live in 3.5 hours (see [[Onboarding playbook]]).
- Route optimization saves 41 minutes of drive time per technician per day ([[Route optimizer]]).
- 94% of SMS appointment reminders are confirmed by the customer ([[SMS reminders]]).

## Words we avoid

"Revolutionary", "AI-powered" as a headline, "seamless". See [[Brand voice]].
"""),
        ("Team directory", """# Team directory

## People

| Name | Role | Owns |
|---|---|---|
| Sam Keller | Founder, CEO | Strategy, fundraising, [[Q1 2027 OKRs]] |
| Maya Ortiz | Head of product | [[Product overview]], [[Roadmap 2027]] |
| Dev Raman | Lead engineer | [[Architecture overview]], [[Incident response runbook]] |
| Priya Nandakumar | Customer success | [[Onboarding playbook]], [[Customer accounts]] |
| Tom Becker | Sales | [[Sales playbook]], [[Pricing and packaging]] |

## Agents

The agent team is coordinated by Demarly on the Desk. See [[Agent roster]] for each agent's job
and [[Agent operating rules]] for what they may do without asking.
"""),
        ("Operating cadence", """# Operating cadence

## Weekly

- **Monday:** pipeline review ([[Sales playbook]]) and the competitor sweep from Competitor Analyst
  ([[Competitor landscape]]).
- **Wednesday:** product triage of support themes ([[Support themes]]).
- **Friday:** metrics digest from Ledger ([[Metrics dashboard definitions]]) and the investor
  update draft on the first Friday of the month ([[Investor update template]]).

## Quarterly

Planning week in the last week of the quarter. Inputs: [[Q1 2027 OKRs]], [[Roadmap 2027]],
churn review from [[Churn analysis Q4 2026]].
"""),
        ("Q1 2027 OKRs", """# Q1 2027 OKRs

## Objective 1: Make Dispatch AI the reason people buy

- KR1: 60% of new trials turn on [[Dispatch AI]] in week one.
- KR2: Route optimizer adoption at 70% of active accounts ([[Route optimizer]]).
- KR3: Ship the technician skills matrix ([[Roadmap 2027]]).

## Objective 2: Grow efficiently

- KR1: Net new MRR of $48k ([[Pricing and packaging]]).
- KR2: Logo churn under 1.8% monthly ([[Churn analysis Q4 2026]]).
- KR3: CAC payback under 9 months ([[Metrics dashboard definitions]]).

## Objective 3: Be known in the trades

- KR1: 12 customer stories published ([[Content calendar]]).
- KR2: Booth and talk at Trades Dispatch Expo ([[Events 2027]]).
"""),
    ]),
    ("Product", """# Product

Fieldnote has four product areas. [[Product overview]] explains how they fit together.

- [[Dispatch board]]
- [[Dispatch AI]]
- [[Route optimizer]]
- [[SMS reminders]]
- [[Technician mobile app]]
""", [
        ("Product overview", """# Product overview

The [[Dispatch board]] is the heart of the product: a live board of jobs and technicians. On top of
it, [[Dispatch AI]] proposes the day's assignments, the [[Route optimizer]] orders each technician's
stops, and [[SMS reminders]] keep customers informed. Technicians work from the
[[Technician mobile app]].

Integrations: QuickBooks for invoicing, Google Calendar for office staff, and a public API.

Pricing is per technician seat; see [[Pricing and packaging]].
"""),
        ("Dispatch board", """# Dispatch board

## What it is

A drag-and-drop board with technicians as rows and the day as columns. Jobs carry customer,
address, job type, skills needed, parts and a time window.

## Key behaviours

- Conflicts (overlapping windows, missing skill) show as a red rule on the job card.
- Unassigned jobs sit in the left rail sorted by time window.
- Dispatchers can lock a job so [[Dispatch AI]] never moves it.

## Known issues

- Large boards (60+ technicians) render slowly on older laptops. Tracked in Linear as FN-812.
- See [[Support themes]] for the top complaints.
"""),
        ("Dispatch AI", """# Dispatch AI

## Summary

Dispatch AI drafts the day's assignments every morning at 5:30 local time. It weighs technician
skills, certifications, drive time from the [[Route optimizer]], customer priority and the
time windows promised in [[SMS reminders]].

## How dispatchers use it

1. Review the draft on the [[Dispatch board]].
2. Accept all, or drag jobs to change them; locked jobs stay put.
3. Publish: technicians get their day in the [[Technician mobile app]].

## Metrics

- Draft acceptance rate: 78% of jobs accepted unchanged (December).
- Time saved per dispatcher: 52 minutes a day (customer survey, n=41).

## Launch

Generally available on 2027-01-20. Launch plan: [[Dispatch AI launch plan]].
"""),
        ("Route optimizer", """# Route optimizer

Orders each technician's stops to minimize drive time while respecting time windows.

## Inputs

Job addresses, time windows, technician start location (home or shop), traffic estimates.

## Results

Saves 41 minutes of drive time per technician per day on average across 212 accounts. Biggest
wins are in sprawling metro areas (Phoenix, Dallas, Atlanta).

## Relationship to Dispatch AI

[[Dispatch AI]] calls the optimizer for every candidate assignment, so drive time is part of the
skill and priority trade-off. See [[Architecture overview]].
"""),
        ("SMS reminders", """# SMS reminders

Automated texts to customers: booking confirmation, day-before reminder, "on my way" with a live
ETA, and a review request after the job.

## Numbers

- 94% confirmation rate on day-before reminders.
- Review requests produce a Google review 11% of the time.

## Incident history

On 2026-12-09 reminders were delayed by up to 3 hours because the SMS provider throttled our
sender pool. Postmortem: [[Postmortem: delayed SMS reminders]].
"""),
        ("Technician mobile app", """# Technician mobile app

iOS and Android. Technicians see their day, navigate, capture photos and signatures, record parts
used and collect payment.

## Offline mode

Works without signal; syncs when back online. Basements and rural jobs depend on this.

## Feedback

Technicians love the one-tap "on my way" (it triggers [[SMS reminders]]). They want a parts
checklist per job type; planned in [[Roadmap 2027]].
"""),
        ("Roadmap 2027", """# Roadmap 2027

## Q1

- [[Dispatch AI]] general availability (January 20).
- Technician skills matrix: certifications and skill levels per technician.
- Board performance for 60+ technician accounts ([[Dispatch board]]).

## Q2

- Parts checklist per job type ([[Technician mobile app]]).
- Membership plans (recurring maintenance agreements).

## Q3

- Multi-location dispatch for franchises.
- Public API v2.

Owner: Maya Ortiz. Inputs come from [[Support themes]] and [[Customer interview synthesis]].
"""),
    ]),
    ("Customers", """# Customers

- [[Ideal customer profile]]
- [[Customer accounts]]
- [[Support themes]]
- [[Customer interview synthesis]]
- [[Churn analysis Q4 2026]]
""", [
        ("Ideal customer profile", """# Ideal customer profile

## Firmographics

- Residential HVAC, plumbing or electrical; 8 to 40 technicians.
- One or two dispatchers, usually the owner's spouse or a long-time office manager.
- Currently on a whiteboard, spreadsheets or [[Jobwise]]; sometimes leaving [[Crewboard]] over cost.

## Triggers

- Hired the 10th technician and the whiteboard broke.
- A dispatcher quit.
- A bad review about a missed window.

## Disqualifiers

Commercial-only contractors with project billing; companies under 4 technicians.

See [[Sales playbook]] for discovery questions.
"""),
        ("Customer accounts", """# Customer accounts

Top accounts by MRR and their health. Health comes from [[Metrics dashboard definitions]].

| Account | Technicians | MRR | Health | Owner |
|---|---|---|---|---|
| Kestrel Ridge HVAC | 46 | $4,140 | At risk | Priya |
| Copperfinch Plumbing | 31 | $2,790 | Healthy | Priya |
| Larkspur Electric | 22 | $1,980 | Healthy | Priya |
| Tallpine Comfort Systems | 58 | $5,220 | Watch | Priya |
| Bluegill Home Services | 17 | $1,530 | Healthy | Priya |

## Notes

- [[Account: Kestrel Ridge HVAC]] is at risk after the SMS incident ([[Postmortem: delayed SMS reminders]]).
- [[Account: Tallpine Comfort Systems]] is evaluating [[Crewboard]] for their franchise expansion.
"""),
        ("Account: Kestrel Ridge HVAC", """# Account: Kestrel Ridge HVAC

## Snapshot

46 technicians in Phoenix. Customer since March 2025. MRR $4,140. Renewal 2027-02-28.

## Health: at risk

- 212 customers missed day-before reminders during the 2026-12-09 incident
  ([[Postmortem: delayed SMS reminders]]).
- Dispatcher Carla Nguyen reports the [[Dispatch board]] is slow with 46 technicians.
- Usage of [[Dispatch AI]] beta dropped from daily to twice a week.

## Plan

1. Credit for December SMS fees (approved by Sam).
2. Early access to the board performance fix ([[Roadmap 2027]]).
3. QBR on 2027-01-08 with the owner, Rick Alvarado.
"""),
        ("Account: Tallpine Comfort Systems", """# Account: Tallpine Comfort Systems

58 technicians across Denver and Boulder. Our largest account.

## Situation

They are opening two franchise locations and need multi-location dispatch, which is on the Q3
[[Roadmap 2027]]. [[Crewboard]] is pitching them hard.

## Our angle

- Total cost: Fieldnote is 38% cheaper at their size ([[Pricing and packaging]]).
- [[Route optimizer]] savings are largest for their spread-out territory.
- Offer design-partner status for multi-location.
"""),
        ("Support themes", """# Support themes

Top themes from Zendesk, last 30 days (412 tickets).

1. **Board performance** on large accounts (19%). See [[Dispatch board]].
2. **Reminder timing** questions after the December incident (14%). See [[SMS reminders]].
3. **QuickBooks sync** duplicates (11%).
4. **Technician app login** on new phones (9%). See [[Technician mobile app]].
5. **Dispatch AI explanations**: "why did it move this job?" (7%). See [[Dispatch AI]].

Harbor tags and summarizes these every Wednesday; see [[Agent roster]].
"""),
        ("Customer interview synthesis", """# Customer interview synthesis

Twelve interviews with dispatchers and owners, November 2026.

## What they value

- "I stopped dreading Mondays." Dispatchers value predictability over raw optimization.
- Owners care about drive time and fuel; the [[Route optimizer]] number sells itself.
- Technicians want fewer phone calls from the office.

## What worries them

- Trusting [[Dispatch AI]] with VIP customers: they want locks and explanations.
- Switching cost from [[Crewboard]] contracts.

## Implications

Lead with time saved per dispatcher; show explanations in the demo ([[Sales playbook]]).
"""),
        ("Churn analysis Q4 2026", """# Churn analysis Q4 2026

## Numbers

- Logo churn: 2.3% monthly average (target under 1.8%, see [[Q1 2027 OKRs]]).
- Revenue churn: 1.6% monthly; expansion offsets part of it.

## Reasons

| Reason | Share |
|---|---|
| Went out of business or sold | 31% |
| Moved to [[Crewboard]] | 22% |
| Never finished onboarding | 19% |
| Price | 14% |
| Other | 14% |

## Actions

Fix onboarding drop-off ([[Onboarding playbook]]) and build a save offer for price objections
([[Pricing and packaging]]).
"""),
    ]),
    ("Go-to-market", """# Go-to-market

- [[Pricing and packaging]]
- [[Sales playbook]]
- [[Competitor landscape]]
- [[Brand voice]]
- [[Content calendar]]
- [[Dispatch AI launch plan]]
- [[Brand deals pipeline]]
- [[Lead outreach playbook]]
- [[Events 2027]]
""", [
        ("Pricing and packaging", """# Pricing and packaging

## Plans

| Plan | Price per technician / month | Includes |
|---|---|---|
| Starter | $49 | [[Dispatch board]], [[Technician mobile app]], [[SMS reminders]] |
| Pro | $79 | Starter + [[Route optimizer]] + QuickBooks |
| Pro + AI | $90 | Pro + [[Dispatch AI]] |

Annual prepay: two months free. Minimum 5 seats.

## Discounting rules

- Sales may give up to 15% for annual prepay plus a case study.
- Anything beyond needs Sam's approval.

## Versus competitors

At 40 technicians we are 38% cheaper than [[Crewboard]] list and 12% more than [[Jobwise]] Grow.
"""),
        ("Sales playbook", """# Sales playbook

## Discovery questions

1. How do you build tomorrow's schedule today?
2. What happens when a technician calls in sick?
3. How many missed windows did you have last month?

## Demo flow

1. Their own day, imported, on the [[Dispatch board]].
2. Press "Draft day" with [[Dispatch AI]]; show the explanation panel.
3. Show drive time saved by the [[Route optimizer]].

## Objections

- "We're locked into Crewboard": see [[Crewboard]] battlecard.
- "Jobwise is cheaper": see [[Jobwise]] battlecard.
- "My dispatcher won't trust AI": locks and explanations ([[Customer interview synthesis]]).
"""),
        ("Competitor landscape", """# Competitor landscape

| Competitor | Segment | Strength | Weakness |
|---|---|---|---|
| [[Crewboard]] | 30+ techs | Breadth, marketing tools | Cost, 3-month onboarding |
| [[Jobwise]] | 1-15 techs | Easy, cheap | Weak dispatch, no optimization |
| [[Hearthline]] | 1-20 techs | Marketing add-ons | Basic routing |

Competitor Analyst sweeps competitor news, pricing pages and social every Monday and posts changes here.
"""),
        ("Crewboard", """# Crewboard

## Battlecard

- Strong for large commercial and multi-trade; overkill for our [[Ideal customer profile]].
- Onboarding takes 8 to 14 weeks; ours takes an afternoon ([[Onboarding playbook]]).
- Pricing is opaque; at 40 technicians customers report $180+ per technician.

## Recent moves

- December 2026: launched "Crewboard Assign" with basic auto-assignment, no route optimization.
- Raising prices 7% for renewals in Q1 2027 (reported by two prospects).

Related: [[Competitor landscape]], [[Account: Tallpine Comfort Systems]].
"""),
        ("Jobwise", """# Jobwise

## Battlecard

- Great for solo operators and small crews; quoting and invoicing are excellent.
- Scheduling is a calendar, not a dispatch board; no skills matching, no [[Route optimizer]] equivalent.
- Customers outgrow it at around 10 technicians, which is our entry point ([[Ideal customer profile]]).

## Recent moves

Added "route view" in November 2026: shows stops on a map but does not reorder them.
"""),
        ("Hearthline", """# Hearthline

Strong marketing add-ons (postcards, review requests). Routing is basic. Rarely a head-to-head
loss for us; shows up mostly in plumbing deals under 10 technicians. See [[Competitor landscape]].
"""),
        ("Brand voice", """# Brand voice

## Principles

- **Plain and specific.** "Saves 41 minutes a day" beats "boosts efficiency".
- **Respect the trades.** Our readers fix things for a living; never talk down.
- **Calm.** We sell a calm day. No exclamation marks in product copy.

## Vocabulary

Say "technician", not "tech" in formal copy. Say "dispatcher", not "scheduler". Say
[[Dispatch AI]] drafts the day; never that it "decides".

Applies to [[Content calendar]] and [[Dispatch AI launch plan]] materials.
"""),
        ("Content calendar", """# Content calendar

## January 2027

| Week | Piece | Channel | Owner |
|---|---|---|---|
| 1 | "The 5:30 a.m. dispatcher" customer story | Blog, LinkedIn | Muse |
| 2 | Dispatch AI launch post ([[Dispatch AI launch plan]]) | Blog, email, X | Claude Duet, Post Writer |
| 3 | Route savings calculator | Website | Muse |
| 4 | Kestrel Ridge-style recovery story (if QBR goes well) | Blog | Claude Duet |

Drafts follow [[Brand voice]]. Social posts are drafted by Post Writer and approved before posting.
"""),
        ("Dispatch AI launch plan", """# Dispatch AI launch plan

## Goal

60% of new trials turn on [[Dispatch AI]] in week one ([[Q1 2027 OKRs]]).

## Timeline

- 2027-01-06: beta customers briefed; quotes collected.
- 2027-01-13: press and analyst briefings.
- 2027-01-20: GA, blog post, email to all customers, webinar.

## Assets

- Launch post (Claude Duet), landing page and visuals (Muse), social thread (Post Writer).
- Competitive angle from Competitor Analyst: [[Crewboard]] "Crewboard Assign" has no route optimization.

## Risks

Beta customers affected by the SMS incident may be cautious ([[Account: Kestrel Ridge HVAC]]).
"""),
        ("Brand deals pipeline", """# Brand deals pipeline

Mercer runs creator sponsorships and co-marketing partners for the [[Dispatch AI launch plan]].
Budget for Q1: $18,000 across creators, max $5,000 per creator unless Sam approves.

## Creators

| Creator | Channel | Audience | Status | Ask |
|---|---|---|---|---|
| Coil and Wrench (Marcus Hale) | YouTube | 480k | Negotiating | Dedicated video + 2 shorts |
| @dana.dispatches | Instagram | 212k | DM sent, awaiting reply | 3 reels + story set |
| Van Shelf Radio | Podcast, YouTube | 65k downloads/ep | Email drafted | Host-read ad, 2 episodes |
| Toolbox Tuesdays Live | LinkedIn live | 31k | Declined (exclusive with [[Crewboard]]) | n/a |

## Partners

- **Mesa Coil Supply** (HVAC distributor, 140 branches): co-branded "dispatch day" webinar; intro via
  [[Account: Tallpine Comfort Systems]].
- **Dispatch Craft Academy**: Fieldnote module in their dispatcher course; revenue share 20%.

## Rules

Pitches follow [[Brand voice]]: plain, specific, no hype. Every email and DM waits for approval
([[Agent operating rules]]). Track every deal in HubSpot under the "Partnerships" pipeline.
"""),
        ("Lead outreach playbook", """# Lead outreach playbook

Relay runs outbound to shops that match the [[Ideal customer profile]].

## Sequence

1. **Day 1, email:** a specific observation about the shop (reviews mentioning missed windows,
   hiring a dispatcher) and the 41-minute drive-time number from the [[Route optimizer]].
2. **Day 3, LinkedIn DM** to the owner: one line, no link.
3. **Day 6, email:** short customer story ([[Content calendar]]).
4. **Day 9, Instagram DM** for shops active there: a 20-second clip of the [[Dispatch board]].
5. **Day 14:** break-up email.

## Lists

Built from HubSpot, Google reviews and job postings for dispatchers. Exclude current customers
([[Customer accounts]]) and anyone under contract with [[Crewboard]] for more than a year.

## Numbers (December)

- 412 prospects contacted, 9.2% reply rate, 23 demos booked, 6 trials.
- Best subject line: "41 minutes a day, per technician".

Objection handling: [[Sales playbook]]. Every send waits for approval ([[Agent operating rules]]).
"""),
        ("Events 2027", """# Events 2027

- **Trades Dispatch Expo**, Orlando, February 9-11: booth 4417 and a talk on dispatch for growing shops.
- **Contractor Growth Summit**, Phoenix, May: attend, meet [[Account: Kestrel Ridge HVAC]] in person.
- **Team offsite**, April: location to be booked by OpenAI Dot.
"""),
    ]),
    ("Operations", """# Operations

- [[Onboarding playbook]]
- [[Metrics dashboard definitions]]
- [[Investor update template]]
- [[Vendor and tool stack]]
""", [
        ("Onboarding playbook", """# Onboarding playbook

## Goal

Live in an afternoon: first day dispatched from Fieldnote within 24 hours of signing.

## Steps

1. Import customers and technicians from CSV or QuickBooks.
2. Set technician skills and home locations.
3. Import tomorrow's jobs; run [[Dispatch AI]] once together.
4. Turn on [[SMS reminders]].
5. Install the [[Technician mobile app]] for every technician.

## Drop-off

19% of churned accounts never finished step 3 ([[Churn analysis Q4 2026]]).
"""),
        ("Metrics dashboard definitions", """# Metrics dashboard definitions

- **MRR:** sum of active subscription prices, monthly. Source: Stripe.
- **Logo churn:** accounts cancelled this month / accounts at start of month.
- **CAC payback:** sales and marketing spend / (new MRR x gross margin).
- **Account health:** weighted score of login frequency, [[Dispatch AI]] usage, ticket volume and NPS.

Ledger posts the Friday digest using these definitions; see [[Operating cadence]].
"""),
        ("Investor update template", """# Investor update template

1. **Headline numbers:** MRR, net new MRR, logo churn, cash and runway.
2. **Wins:** two or three, specific.
3. **Lowlights:** honest; include the [[Postmortem: delayed SMS reminders]] if relevant.
4. **Asks:** intros to multi-location operators.

Claude Duet drafts it on the first Friday of the month from [[Metrics dashboard definitions]]; Sam edits
and sends.
"""),
        ("Vendor and tool stack", """# Vendor and tool stack

| Need | Tool |
|---|---|
| Email and calendar | Google Workspace |
| Chat | Slack |
| Docs | Notion |
| CRM | HubSpot |
| Issues | Linear |
| Code | GitHub |
| Support | Zendesk |
| Billing | Stripe |
| SMS | Twilio, with a second sender pool since December ([[Postmortem: delayed SMS reminders]]) |

All of these are connected in Demarly so agents can read them; writes need approval
([[Agent operating rules]]).
"""),
    ]),
    ("Engineering", """# Engineering

- [[Architecture overview]]
- [[Incident response runbook]]
- [[Postmortem: delayed SMS reminders]]
""", [
        ("Architecture overview", """# Architecture overview

- **Web app:** Next.js behind a CDN.
- **API:** Python services, Postgres for state.
- **Optimizer:** a Rust service behind the [[Route optimizer]] and [[Dispatch AI]].
- **Messaging:** Twilio for [[SMS reminders]], with a queue and retry policy.
- **Mobile:** React Native ([[Technician mobile app]]).

Observability: Sentry for errors, Grafana for metrics. On-call: [[Incident response runbook]].
"""),
        ("Incident response runbook", """# Incident response runbook

## Severity

- **SEV1:** dispatch board down or reminders not sending for all customers.
- **SEV2:** degraded for some customers.
- **SEV3:** cosmetic or single account.

## Steps

1. Sentinel opens an incident channel in Slack and pages the on-call engineer.
2. Post a status update every 30 minutes.
3. After resolution, write a postmortem within 3 business days.

Example: [[Postmortem: delayed SMS reminders]].
"""),
        ("Postmortem: delayed SMS reminders", """# Postmortem: delayed SMS reminders

## Summary

On 2026-12-09 from 14:10 to 17:25 MT, day-before [[SMS reminders]] were delayed up to 3 hours
for 61 accounts. Severity SEV2 ([[Incident response runbook]]).

## Cause

Our Twilio sender pool hit a carrier throughput limit after a 4x spike from a holiday campaign
by two large accounts. Retries backed off too slowly.

## Impact

8,940 reminders delayed; 212 Kestrel Ridge HVAC customers missed their window reminder
([[Account: Kestrel Ridge HVAC]]).

## Actions

- Second sender pool (done).
- Faster retry with jitter (done).
- Per-account sending caps (in progress, Dev).
"""),
    ]),
    ("Agent playbooks", """# Agent playbooks

How the agent team works. Every agent can read this knowledge base through Demarly.

- [[Agent roster]]
- [[Agent operating rules]]
- [[Handoff brief template]]
""", [
        ("Agent roster", """# Agent roster

| Agent | Runs on | Job |
|---|---|---|
| Demarly | Demarly | Orchestrator: routes work from the Desk |
| Claude Duet | Claude Duet | Chief of staff: briefs, investor updates, long-form writing |
| Claude | Claude | Knowledge base editor: keeps pages current |
| OpenAI Dot | OpenAI Dot | Inbox, calendar and travel |
| Hermes | Hermes on our VPS | Analyst: surveys, spreadsheets, pricing models |
| Muse | Muse | Creative: visuals, landing pages, brand ([[Brand voice]]) |
| Grok Bot | Grok Bot | Lead of the Grok team; splits work across its subagents |
| Researcher | Grok Bot (subagent) | Sourced research on X, Reddit and trade forums |
| Competitor Analyst | Grok Bot (subagent) | Competitor watch ([[Competitor landscape]]) |
| Social Listener | Grok Bot (subagent) | Social listening on X and Reddit |
| Post Writer | Grok Bot (subagent) | Drafts social posts ([[Content calendar]]) |
| Mercer | Demarly agent | Brand deals: creator sponsorships and partners ([[Brand deals pipeline]]) |
| Relay | Demarly agent | Lead outreach by email and DM ([[Lead outreach playbook]]) |
| Ledger | Demarly agent | Finance and metrics digest ([[Metrics dashboard definitions]]) |
| Harbor | Demarly agent | Support triage ([[Support themes]]) |
| Sentinel | Demarly agent | Incident watch ([[Incident response runbook]]) |

Rules: [[Agent operating rules]].
"""),
        ("Agent operating rules", """# Agent operating rules

1. Read before you write: search the knowledge base and cite pages in results.
2. Every connector write (email, Slack post, CRM change) waits for approval on the Desk.
3. Ask a question instead of guessing when a brief is ambiguous.
4. Propose knowledge base edits; Claude and Sam accept them.
5. Never contact a customer directly without approval; see [[Customer accounts]].

Briefs follow the [[Handoff brief template]].
"""),
        ("Handoff brief template", """# Handoff brief template

- **Goal:** one sentence.
- **Context:** links to pages, e.g. [[Customer accounts]] or [[Q1 2027 OKRs]].
- **Constraints:** budget, tone ([[Brand voice]]), deadline.
- **Done when:** what the result must contain.

Demarly fills this in automatically from the Desk conversation.
"""),
    ]),
    ("Meetings and decisions", """# Meetings and decisions

- [[Decision log]]
- [[Weekly sync 2026-12-14]]
""", [
        ("Decision log", """# Decision log

| Date | Decision | Why |
|---|---|---|
| 2026-12-15 | GA date for [[Dispatch AI]] is 2027-01-20 | Beta acceptance rate above 75% |
| 2026-12-11 | Credit December SMS fees for affected accounts | [[Postmortem: delayed SMS reminders]] |
| 2026-12-02 | Pro + AI priced at $90 | Willingness-to-pay survey ([[Pricing and packaging]]) |
| 2026-11-20 | Multi-location moves to Q3 | Focus on [[Q1 2027 OKRs]] |
"""),
        ("Weekly sync 2026-12-14", """# Weekly sync 2026-12-14

## Attendees

Sam, Maya, Dev, Priya, Tom. Claude Duet took notes.

## Notes

- Pipeline: 14 open deals, $31k MRR weighted ([[Sales playbook]]).
- [[Account: Kestrel Ridge HVAC]] QBR set for 2027-01-08; Priya leads.
- Competitor Analyst flagged [[Crewboard]] "Crewboard Assign"; adjust [[Dispatch AI launch plan]] messaging.
- Dev: per-account SMS caps ship next week ([[Postmortem: delayed SMS reminders]]).

## Actions

- Claude Duet: draft the December investor update ([[Investor update template]]).
- Muse: launch visuals.
- OpenAI Dot: book the April offsite ([[Events 2027]]).
"""),
    ]),
]

SOURCES = [
    (
        "Call notes: Kestrel Ridge HVAC escalation",
        "kestrel-ridge-call-notes.md",
        """# Call notes: Kestrel Ridge HVAC escalation

Date: 2026-12-10. Attendees: Rick Alvarado (owner), Carla Nguyen (dispatcher), Priya (Fieldnote).

Rick: "Two hundred customers didn't get their reminder. My techs showed up to empty houses."
Carla says the board is slow every morning with 46 technicians and she has stopped using the
Dispatch AI draft because it takes too long to load.

Asks: a credit for December, a date for the board performance fix, a direct line to engineering.
Renewal is 2027-02-28. Rick mentioned Crewboard called him last week.
""",
    ),
    ("Dispatcher survey results, November 2026", "dispatcher-survey.md", """# Dispatcher survey results, November 2026

41 responses from dispatchers at Pro + AI beta accounts.

- Time saved per day with Dispatch AI: median 52 minutes.
- "I trust the draft for routine jobs": 81% agree.
- "I want to see why a job moved": 73% agree.
- Most requested: explanations, VIP locks, parts awareness.

Quote: "The route ordering alone paid for it. The draft is a bonus on quiet days."
"""),
    (
        "Crewboard Assign announcement (summary)",
        "crewboard-assign.md",
        """# Crewboard Assign announcement (summary)

Announced 2026-12-03 at their customer summit. Auto-assignment by skill and availability for
accounts over 25 technicians. Add-on priced per location. No drive-time optimization mentioned;
a map view shows stops but does not reorder them. Available Q2 2027 in limited release.
"""),
]
