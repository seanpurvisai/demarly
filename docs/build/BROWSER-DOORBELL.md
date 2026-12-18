# Browser doorbell

December 2, 2026

The local prototype uses Playwright and Chromium. The hosted implementation uses **Cloudflare Browser Run on Workers Paid**, with an interactive Live View for sign-in and fresh browser sessions for rings. Verify each target's permissions and sign-in flow before enabling it. Grok Bot documents an authenticated routine webhook for accounts that can create one. Use that supported wake where available and keep the doorbell as an opt-in mailbox transport for agents without a usable webhook. [Grok Bot routine triggers](https://docs.grok.com/grok-bot/routine-triggers) · [Cloudflare Live View](https://developers.cloudflare.com/browser-run/features/live-view/)

## Browser options

- **Cloudflare Browser Run** (hosted): browser sessions over CDP, an interactive Live View for sign-in, and fresh isolated contexts for rings. Session state is exported as a Playwright cookie and origin-storage snapshot, encrypted by Demarly and restored per ring. [Playwright](https://developers.cloudflare.com/browser-run/playwright/) · [Limits](https://developers.cloudflare.com/browser-run/limits/) · [Pricing](https://developers.cloudflare.com/browser-run/pricing/)
- **Playwright on your own machine** (local): a headed Chromium window for sign-in and a new browser context per ring. A remote version would need an isolated display and an owner-authenticated streaming gateway. [Playwright auth state](https://playwright.dev/python/docs/auth)
- Other hosted browsers (for example Browserbase) can work the same way if they let Demarly export and restore its own encrypted state; none is implemented.

## Hosted implementation

The FastAPI container calls the Browser Run HTTP session API to create and close sessions, open the vendor tab, and mint a five-minute interactive **tab-mode** Live View link. It connects existing Python Playwright to the browser-level CDP WebSocket for cookie capture, cold restoration and the fixed send. A Worker browser binding would use Cloudflare's JavaScript Playwright or Puppeteer and require a second browser-control layer between FastAPI and the Worker. Quick Actions are stateless, and the REST lifecycle API alone does not drive chat controls. Container Chromium would require a browser image and an interactive display relay. Cloudflare Live View handles the owner's input directly, avoids a custom screenshot relay, and needs no Cloudflare account for the owner. This flow uses the owner's Save session action as the signal to resume. [Browser Run integration options](https://developers.cloudflare.com/browser-run/get-started/) · [CDP and HTTP sessions](https://developers.cloudflare.com/browser-run/cdp/session-management/) · [Live View](https://developers.cloudflare.com/browser-run/features/live-view/)

**Setup and storage.** Demarly serves the link only to the authenticated owner, with no-store and no-referrer headers. Treat the link as a short-lived credential. The API binds its own setup handle to the owner, tenant, agent, MCP link, selected browser tab and previous vault revision. It keeps the Live View link out of persistent storage, disables recording, and schedules a durable close at five minutes. Saving verifies the original tab and first-party cookies in a fresh isolated context without sending a message. Cancel and save close the setup browser. Browser Run's inactivity limit also covers lost API responses. Login, MFA, and any human interaction happen in Cloudflare's viewer. Use a same-tab sign-in flow. [Live View link lifetime and scopes](https://developers.cloudflare.com/browser-run/features/live-view/) · [Browser Run limits](https://developers.cloudflare.com/browser-run/limits/)

**Rings.** Demarly encrypts the selected chat URL and first-party cookies with the existing Fernet key. Hosted wakes open that exact URL in a fresh isolated context and send only `Check your Demarly inbox.` The hosted path keeps no failure screenshots, page HTML, or chat messages. It checks for access blocks and verifies unique, expected chat controls and an empty composer. Disconnect removes Demarly's saved copy and disables its browser wake. Use the vendor's account settings to invalidate the vendor session itself.

### Cloudflare configuration

The existing Worker forwards the following optional bindings into the API container. Restart or replace the API container after setting them so it receives the new environment. The hosted stack already provides outbound Internet access, `SECRETS_KEY`, automatic migrations and the job worker. The API image already installs Playwright, and this path uses only its CDP client.

| Binding | Value |
|---|---|
| Worker variable `DOORBELL_BACKEND` | `cloudflare`. The default is `local` for the existing Playwright CLI. |
| Worker variable `DOORBELL_CF_ACCOUNT_ID` | The 32-character Cloudflare account ID for Browser Run. |
| Worker secret `DOORBELL_CF_API_TOKEN` | A custom API token scoped to that one account with **Account → Browser Rendering → Edit**. |
| Optional Worker variable `DOORBELL_CF_DOMAINS` | JSON object mapping `muse` and/or `grok_bot` to arrays of additional public hostnames required for sign-in, resources and API calls. Demarly always includes the target host. Example shape `{"muse":["approved-auth-host.example"]}`. Add only hosts you have verified the target needs. |
| Optional Worker variable `DOORBELL_MUSE_TARGET` | JSON with the authenticated chat's exact `chat_path` on `https://muse.ai` and verified, distinct Playwright selectors `composer`, `send`, `signed_in` and `signed_out`. The signed-in marker must identify the intended chat. Without a profile, the Muse doorbell control stays hidden. |

There is no Browser Run Worker binding, Worker package or browser binary to add. Migrate `1101_doorbell_sign_ins.sql` alongside the existing doorbell migration. Browser Run bills launch and idle time as browser time; see [Browser Run pricing](https://developers.cloudflare.com/browser-run/pricing/) · [Session permissions](https://developers.cloudflare.com/browser-run/cdp/session-management/)

### Try it with Muse

1. Connect Muse as a mailbox agent, confirm it can call the Demarly MCP inbox, and verify its manual or scheduled inbox fallback. Qualify the authenticated Muse web route, its chat controls and required auth/CDN hosts before setting the profile. Meta confirms web sign-in and a Chat tab. The authenticated route, selectors, first-party cookie restoration, and permission for automated sends need checking on your own account. [Meta Muse web app](https://muse.ai/) · [Meta Muse help](https://www.meta.com/en-gb/help/superintelligence/1331373868832401/)
2. On the registered Muse agent's detail page, under **Browser doorbell**, select **Start sign-in** and **Open sign-in tab**. Complete login and MFA yourself, select the intended private chat in the original tab, leave its composer empty, and return to Demarly to choose **Save session**. The preview link is valid for five minutes.
3. After Save succeeds, choose **Send test nudge and enable**. Check that Muse received the fixed text and can check the MCP inbox. The button confirms browser submission. For end-to-end verification, dispatch a small handoff and confirm MCP acceptance and completion. If sign-in, restoration or the send is blocked, use the already configured inbox fallback.

The existing connect-attempt delivery proof can use the same saved session and verifies acceptance plus completion through MCP. A connect-wizard setup step can reuse the panel's owner operations. Start with `POST /api/doorbell/{agent}/sign-ins`, then call `POST /api/doorbell/{agent}/sign-ins/{id}/save` or `DELETE /api/doorbell/{agent}/sign-ins/{id}`. After saving, use the existing connect-attempt delivery endpoint with `wakes_via_browser` to run its MCP-backed check.

Cloudflare identifies Browser Run sessions as bot traffic and adds non-configurable identification headers. A successful sign-in can still be followed by an automation block. Qualify unattended wakes only where the target allows them and keep the scheduled MCP check available. [Browser Run FAQ](https://developers.cloudflare.com/browser-run/faq/) · [Automatic request headers](https://developers.cloudflare.com/browser-run/reference/automatic-request-headers/)

## Terms and account risk

- **Grok Bot / SpaceXSI.** Consumer Terms under “What You Cannot Do” incorporate the Acceptable Use Policy. The policy forbids “Accessing the Services through unauthorized automated or non-human means” and separately bars circumventing safeguards without authorization. The user's manual login proves account access. Confirm with SpaceXSI that unattended UI sends through this integration are authorized before enabling live use. [Consumer Terms](https://spacexsi.com/legal/terms-of-service) · [Acceptable Use Policy](https://spacexsi.com/legal/acceptable-use-policy)
- **Cursor-hosted surface.** Cursor Terms §1.5(viii) bars harvesting, scraping or extracting data from the service. §1.5(vi) bars probing, scanning or attempting penetration. Review the applicable account agreement with Cursor, including whether browser snapshots and narrowly scoped diagnostics are allowed. The automated wake uses chat control state to send a fixed nudge. A failure image can contain visible chat information and stays encrypted and owner-only. [Cursor Terms of Service](https://cursor.com/terms-of-service)
- **Cloudflare.** Self-Serve Agreement §2.5.4 places responsibility for third-party rights on the customer, §2.6 prohibits spamming and technical abuse, and §3 places use of interoperating third-party products at the customer's discretion under the separate applicable terms. Keep the Cloudflare API credential on the server. Using Browser Run gives Demarly a browser session. The target's permission to automate is a separate question. [Cloudflare Self-Serve Subscription Agreement](https://www.cloudflare.com/terms/)
- **Browserbase.** “Accessing the Platform and Account Security” bars uses outside the intended purpose and requires protecting account credentials. The prohibited-use list also restricts automated access to the Browserbase platform and bars abuse of account and plan limits. Use the documented session API and Live View under the applicable plan. Keep the API key private and review the vendor's retention and access terms before sending sign-in traffic or storing a Context there. [Browserbase Terms of Use](https://www.browserbase.com/terms-of-service) · [Context deletion](https://docs.browserbase.com/platform/browser/core-features/contexts#context-expiration)
- **Self-hosted Playwright.** The Python library is Apache 2.0. The target's access restrictions still apply when the browser runs locally or in our container. Check the target terms again before adding Duet, Muse or another site. [Playwright Python license](https://github.com/microsoft/playwright-python/blob/main/LICENSE)

## Mailbox behavior and recovery

The mailbox adapter uses per-agent `adapter_config.wake = "doorbell"`. It owns inbox visibility, accepted work, follow-ups and stop behavior. Reusing it keeps the MCP contract and scheduled pickup in one place. The inbox is committed before the browser runs. The browser types the fixed nudge and checks that the composer cleared after Send. The local prototype can also append a validated handoff ID. Acceptance and results come through MCP.

Postgres commits a single attempt per handoff before opening Chromium. A restart after Send can leave the result uncertain. The same handoff stays available through MCP and the browser never repeats that attempt. Active follow-ups are picked up by the agent's next inbox check. Both transports retain first-party cookies only. The session and any local failure screenshot are encrypted using Demarly's existing Fernet code and scoped to tenant, agent and link. Replacing or revoking the session deletes the previous screenshot. The owner status endpoint and handoff event show **Needs your attention** on failure. The browser shuts down and future handoffs use inbox checks until the owner saves a replacement session.

| Failure | What Demarly and the owner do |
|---|---|
| Session expired or login required | Keep the inbox available. The owner opens headed sign-in or Live View and saves a new session. |
| CAPTCHA, HTTP 403/429 or other block | Stop the browser and use scheduled MCP checks. Treat the challenge as an access decision. |
| Chat route or controls change | Stop before sending when the selected destination or controls cannot be confirmed. Verify the target definition and rerun the fake-site tests before re-enabling. |
| Two-factor authentication | Pause automatic wakes. The owner completes the vendor's two-factor flow during a new sign-in. |
| Timeout or unconfirmed submission | Keep the inbox available and show the wake status. Check MCP for acceptance. Local mode can save a masked screenshot when Chromium can still capture the page. |

Before enabling the doorbell, configure an agent-side scheduled inbox check and verify it can reach the Demarly MCP tools. For Grok Bot, create a time-based routine at a supported cadence, starting at five minutes. Ask it to call `handoff_inbox` for its registered Demarly agent ID with `include_active: true`, then process new work and follow-ups using the [Demarly skill](../../skills/demarly/SKILL.md#handoffs). A schedule can run late. If the owner has no working schedule, have the agent check manually. Demarly keeps the inbox available in either case. [Routine scheduling and limits](https://docs.grok.com/grok-bot/routine-triggers#limits)

## Local prototype

Use an interactive Windows desktop session and the test database. Connect and register the intended mailbox agent against that database first so it has an `agt_...` ID and a link with `handoffs:work`. The Bot needs a Demarly MCP URL it can reach for the inbox check. The headed CLI starts at [Cursor's Bot onboarding](https://cursor.com/bot/onboarding), which redirects to the Bot sign-in flow. Grok's [product FAQ](https://docs.grok.com/grok/faq) distinguishes Grok Bot from the ordinary grok.com chat. The authenticated conversation route, selectors and session restoration need verification on your account. The CLI requires a chat-specific URL and a unique composer before saving. [Grok Bot setup](https://docs.grok.com/grok-bot/get-started)

From the repository root with local Postgres on port 5433:

```powershell
Set-Location api
$env:DATABASE_URL = 'postgresql://demarly:demarly@127.0.0.1:5433/demarly_doorbell'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.venv\doorbell-browsers'
uv sync
uv run playwright install chromium
uv run python -m demarly.scripts.migrate --create
$agent = 'agt_replace_with_your_agent_id'
uv run python -m demarly.features.doorbell sign-in $agent
```

In the Chromium window, sign in by hand and complete any two-factor prompt. Open the intended private Bot conversation in the original tab and leave its composer empty. Press Enter in PowerShell to save. If the page is a generic Grok chat, the app sends you to a desktop client, or the CLI cannot verify the chat, stop there and use the scheduled check. Once the target has authorized the automated send, run this once and check the selected chat for the nudge. This test can trigger the Bot's configured inbox check.

```powershell
uv run python -m demarly.features.doorbell ring-test $agent
```

With the scheduled fallback verified and a successful test, enable automatic handoff wakes:

```powershell
uv run python -m demarly.features.doorbell enable $agent
```

The API server needs the same database and secrets key as the CLI. Run it on port 8240 with `uv run python -m demarly.scripts.serve --port 8240`. While signed into Demarly, open `http://127.0.0.1:8240/api/doorbell/<agent>` for status, or append `/screenshot` to see the latest failure image. The CLI can delete Demarly's local copy immediately and reopen a temporary Chromium context for manual sign-out:

```powershell
uv run python -m demarly.features.doorbell revoke $agent --sign-out
```

Sign out in Chromium, then press Enter to close it. If the site won't open or is already blocked, revoke the session in the provider's account settings. Run `uv run pytest -q tests/doorbell` from `api` for the local fake chat and Postgres end-to-end checks.
