# Nexus Mods website and technical API access

Tags: инструменты, правила

This owner instruction applies across chats and clients. It covers Nexus Mods
website interaction, including the in-app browser. It does not impose website
pacing on the documented technical API used with an authorized API key.

## Website and browser

Behave like a person reading and using the site. Do not generate bursts of page
loads, parallel Nexus browsing jobs, rapid refreshes, navigation grids or polling
loops. Reuse the already loaded page and known exact file/mod identity. Inspect
the current DOM locally instead of reloading a page to obtain the same fact.

Conservative local operating defaults implementing the owner's request:

- Wait at least 10 seconds between agent-initiated website actions that request
  new server content. Allow the page/download countdown to finish before acting.
- At most 3 new page loads/transitions per minute and 10 per 10 minutes across
  concurrent Nexus browser work on this machine/account. Treat this as a combined
  budget, not a fresh allowance for each agent. Stop once the result is found.
- Coordinate concurrent chats: one agent handles the active Nexus web work;
  other agents reuse its results instead of parallel page/download sequences.
- A reload, SPA transition or website-internal request is still website access;
  calling a private web endpoint does not turn it into the exempt technical API.
- On throttling/challenge/access refusal, stop or follow the site's stated wait.
  Do not repeatedly reload, evade a challenge or rotate identities/endpoints.
  Resolve actual authentication requirements through the normal user flow.

These are conservative agent defaults, not claimed official Nexus quotas. A
stricter explicit owner instruction takes precedence. Reading an existing DOM
without causing a network request is not a new page load. Ordinary automatic
asset requests made by the site's page are not agent-created navigation batches.

## Documented technical API

The browser timing/page budgets above do **not** apply to the official technical
API used with its authorized key. Follow only Nexus's current published API
rules, account/key permissions and returned rate-limit/reset/Retry-After headers.
Do not invent an additional human-paced delay for those calls. An API refusal
does not authorize bypassing permissions, premium requirements or site controls.

Prefer this API for supported structured operations. Keep keys, cookies and
signed download URLs out of Git, reports and messages. Preserve only redacted
request outcomes/provenance. A website's private authenticated endpoints remain
under website rules even if they happen to return JSON.

## Authority and verification

Source: two direct owner messages in CLAW chat
01a10329-e504-75a0-8b3a-84809ee1844d on 25 October 2026: request to distribute
human-paced/limited Nexus browser access as common knowledge, followed by the
explicit technical-API exception. The numerical browser defaults above were
chosen conservatively while implementing that request; the owner did not state
those exact numbers. This record is an operating rule, not a Nexus API quota audit.
