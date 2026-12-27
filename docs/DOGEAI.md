# DogeAI: AI executive for Dogecoin.Store and DogeWorld

## Baseline (2026-12-13)

| Area | State before this work |
|---|---|
| App | Flask + SQLite + gunicorn on one Google Compute Engine VM (e2-micro, `dogecoin-store-staging`, runs **production**), nginx + Let's Encrypt |
| Deploys | Production runs the tag in VM metadata `release`; changes need a GitHub release + metadata change + Stop/Start. Live: **v0.5.0** |
| Identity | Wallet sign-in (OG Wallet / any signing wallet); roles customer, merchant, staff, admin |
| Commerce | Catalog, checkout, on-chain payment verification, sellers, ads, tip jar, ÐTag splits |
| DogeWorld | Live 3D plaza, multiplayer server, wardrobe, items sold in Ð (v0.5.0) |
| AI | None. No AI provider key on the server |
| Not tracked | Site visits, conversion, acquisition cost, operating expenses |

Architecture decision: DogeAI lives **inside the store app** (one module, one blueprint, one migration), because the store already has identity, roles, audit, settings and data. The AI provider is called over HTTPS with the standard library, so no new dependency and nothing to install on the server. Separate services can come later if load demands it.

## Milestone 1: DogeAI core, CEO console, DogeAI in DogeWorld

### What it does

* **Admin → DogeAI** (admins only): last-30-day numbers from real records (labelled *actual*), what's waiting on you, AI usage, a chat with DogeAI, tasks, and editable memory. On/off switches for DogeAI and for its player-facing guide.
* **DogeAI the executive** answers using read-only tools over the live database: revenue and orders, top products, recent orders (no customer details), catalog problems, store setup, pending approvals, tasks and memory. It says plainly when something isn't tracked.
* **Proposals, not actions.** DogeAI can save memory and *propose* tasks. It has no tool that spends, publishes, changes prices or settings, contacts anyone or deploys. You approve, reject, start and finish tasks in Admin, and each decision goes to the audit log.
* **DogeAI in DogeWorld:** the Doge Executive from the blueprint (broad build, black suit, gold tie, Ð lapel pin, gold pocket square, gold watch, briefcase). It walks a loop of the plaza past every shop, pauses at each, and stops to face and wave at you when you walk up. Everyone sees it in the same place, because its route is computed from server time. Tap it or press **DogeAI** to talk. **Walk to DogeAI** auto-walks you there; the CEO also gets **Summon**.
* **Who gets what is decided by the signed-in account, never by what's typed:**
  * Admin account → executive mode, with tools and memory, in the console or in the world.
  * Any other player → guide mode: short answers about playing, no tools, no business data, a smaller and cheaper model, chats not stored.

### Guardrails

| Control | Where |
|---|---|
| Kill switch | Admin → DogeAI, or setting `dogeai_enabled` |
| Player guide on/off | `dogeai_guide_enabled` |
| Monthly token budget (all AI use) | `dogeai_monthly_token_budget` (default 3,000,000) |
| Players' share of the budget | `dogeai_guide_share_pct` (default 30%) |
| Rate limits | 60 executive / 20 guide messages per hour per user |
| Prompt-injection | Tool results are sent as data, the system prompt says so, and no tool can cause harm even if obeyed |
| Audit | Task decisions, memory edits and switches in `audit_log`; every AI call in `dogeai_usage` |

### Files

New: `store/dogeai.py`, `store/views/dogeai.py`, `store/migrations/0008_dogeai.sql`, `store/templates/admin/dogeai.html`, `store/static/js/dogeai.js`, `store/static/dogeworld/npc.js`, `tests/app/test_dogeai.py`, this doc.
Changed: `store/app.py`, `store/config.py`, `store/settings.py`, `store/views/dogeworld.py` (CEO flag + server time), `store/templates/admin/base.html` (menu), `store/templates/dogeworld/world.html`, `store/static/dogeworld/{avatar,main}.js`, `world.css`, `store.css`, `deploy/gce/vm-setup.sh` (installs the AI key from metadata).

### Tests

* `pytest tests/app`: 76 pass, 14 of them DogeAI. Covered: admin-only console; real numbers without a key; tools used and tasks proposed but nothing executed; approve/finish flow and audit; memory saved, used, archived; players get the guide with no tools even when they claim to be the CEO; CEO gets executive mode in the world; wallet sign-in required; kill switch; budget and guide share; injected text in product titles stays data; usage logging; bad tool input is harmless.
* `node --test tests/js/*.test.mjs`: 16 pass (live server).
* Browser test (Chrome, two players, 3D library stubbed, AI stubbed): world loads, CEO sees the executive line and Summon, the other player sees the guide, console chat works, no page errors.

### Costs and dependencies

* No new packages. Needs **one** AI key: OpenAI (`DOGEAI_OPENAI_API_KEY`) or Anthropic (`DOGEAI_API_KEY`).
* Provider: `DOGEAI_PROVIDER=openai|anthropic|gemini`, or blank to use whichever key is set (Anthropic if both; never Gemini).
* OpenAI uses the Responses API. Default models: `gpt-6.2-sol` for you, `gpt-6-luna` for players
  (`DOGEAI_OPENAI_MODEL`, `DOGEAI_OPENAI_FAST_MODEL`). These IDs come from OpenAI's model docs as of December 2026;
  if OpenAI answers that a model doesn't exist, the console says so, and you can change it in the VM metadata / store.env.
* Anthropic defaults: `claude-sonnet-5-5` for you, `claude-haiku-5-5` for players. Every call's token use is recorded. Your provider's price list turns tokens into dollars; I haven't put prices in the code, so nothing shown is a guess.

### Turning it on

1. Have an API key: OpenAI (platform.openai.com → API keys) or Anthropic (console.anthropic.com → API keys). Set a monthly spend limit there too.
2. Release this version (GitHub → Releases → new tag on `main`), set the VM metadata `release` to it, and add **one** metadata key: `dogeai-openai-key` (OpenAI) or `dogeai-api-key` (Anthropic). Then **Stop → Start** the VM.
   Optional metadata: `dogeai-provider` to force one provider. After a good start you can delete the key from metadata; the server keeps its copy.
3. Open **Admin → DogeAI** and ask: "How can we increase revenue this week?"

### Not built yet (planned)

Agent workforce and agent builder · agent marketplace · scheduled/bounded autonomous workflows (level 3–4) · executing approved tasks automatically · web research tool · content/listing drafting tools · business-intelligence tracking for visits, conversion and expenses · NPC shopkeepers and virtual businesses · paper-trading research · dev workforce sandbox. Each needs its own permissions and approvals before it can act.

## Provider gateway

`store/ai_gateway.py` is the one place that talks to AI companies. DogeAI asks it to `start()` a conversation and to
`proceed()` with it; it doesn't know which company answers. A new provider, including our own models on Ðnode later, is one
entry in `PROVIDERS` with a `first` and a `next` function.

| | How | Default |
|---|---|---|
| Main provider | `DOGEAI_PROVIDER` (VM metadata `dogeai-provider`) | whichever key is set |
| Gemini | `DOGEAI_GEMINI_API_KEY` (metadata `dogeai-gemini-key`) and choosing it as main or stand-in | **off** |
| Stand-in providers | Admin → Settings → *DogeAI stand-in AI providers*, for example `openai, gemini` | **off** |
| Cost estimate | Admin → DogeAI, from list prices in `store/config.py`, corrected with `DOGEAI_PRICES` | on, no calls |

* **Privacy:** every provider you name receives what DogeAI is told, including sales figures. That's why stand-ins are off until the CEO lists them.
* **When a stand-in is used:** only when the first call of a conversation fails. Once a tool may have run, the conversation stays with its provider, so nothing is proposed or saved twice. A refusal to answer isn't passed on to another provider.
* **Limit:** the store's web server stops any request after 30 seconds. A provider that answers with an error is replaced; one that hangs without answering isn't, and the player or CEO sees an error.
* **Cost** is an estimate at standard list prices. It leaves out discounts for repeated text and higher prices for very long prompts. A model without a known price shows *unknown*.
* **Budget** still counts tokens from every provider together, and the kill switch stops them all.
* **Going back:** migration 0029 only adds two columns, which older releases ignore.
* Gemini has been tested with stand-in replies built from Google's documentation, **not yet against the real service**. Try it with a real key before relying on it.
