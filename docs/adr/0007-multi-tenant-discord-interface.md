# 0007 — Multi-tenant Discord-interactive interface

## Status

Accepted, 2026-12-23. Amends ADR 0003 (Discord-first delivery).

## Context

The original design (grilling 2026-11-29) was a personal single-tenant tool:
plain webhooks delivered briefings to one Discord server, a public sanitized
landing page served as showcase, and a single-admin web panel configured
everything. Grilling on 2026-12-23 pivoted the product: the owner plus
invite-only subscribers, Discord as the only interaction surface, and no admin
panel at all.

Hosting reality still binds: SEOHost shared hosting, single FastAPI app under
Passenger, in-process APScheduler. A persistent Discord Gateway websocket is
not reliable on that host; Discord slash commands arrive as HTTP interactions
instead, which fit a request-driven FastAPI app.

## Decision

- **Tenancy & access:** multi-tenant schema from day 1. Owner is subscriber #1
  with an owner role. Subscribers are invite-only (owner invites member →
  grants role → bot provisions private category). No self-serve signup,
  billing, or quota enforcement in MVP (deferred backlog #68/#69).
- **Interaction transport:** Discord HTTP interactions (slash commands,
  modals, buttons) on a signature-verified FastAPI endpoint. Initial response
  within Discord's 3-second limit via deferred ack + follow-up edit; no
  Gateway websocket, no message-content intent. Public HTTPS is a hard
  prerequisite (#48). Command names/arguments stay English; each subscriber
  picks feed/reply language (PL/EN, default EN).
- **Channel map:** per-subscriber private category with fixed channels:
  `#assistant`, `#purchased`, `#stocks`, `#etfs`, `#bonds`, `#crypto`
  (under-construction placeholder only), `#investors`, `#daily`. Bot-provisioned;
  users cannot create, delete, or rename channels or change routing. Shared
  server-global channels: `#howto` (manual) and `#requests` (source/portfolio
  requests in threads, public discussion, owner-only approve/deny buttons).
  Shared group/overview channels are in scope; design discussion follows once
  core works (#66).
- **Commands & config agent:** `/track add|remove`, `/purchase add|edit|remove`,
  `/source request`, `/source list`, `/investor request`,
  `/myfund link|unlink`, `/settings language`, `/config show`, `/status`.
  Free-text in modals passes a cheap triage gate first: off-topic instructions
  and secret-like input are refused; only triaged input reaches the strong
  config agent (ADR 0002 token economy). The agent prints a proposed config
  diff; the author approves with buttons (~15 min expiry, author-only; newer
  proposal replaces older); apply writes an audit row.
- **Sources & relevance:** two source states — `approved` (opt-in per
  subscriber; fetched only while ≥1 subscriber opts in) and `default-checked`
  (fetched every cycle). Fetches are shared globally and cached by URL hash;
  subscribers see filtered views of the same corpus, never separate fetches.
  New URLs enter through `#requests` and require owner approval; owner can
  promote approved → default-checked. Relevance includes country/global macro
  news (rates, CPI, politics, geopolitics) as market-mood input, not only
  company/finance articles. Crypto is a placeholder channel only.
- **Purchased & myfund:** manual purchase ledger while no private myfund wallet
  is linked: `/purchase` modal fields include wrapper IKE/IKZE/OKI; omitted
  wrapper = regular taxable purchase. Myfund linking: OAuth primary path
  (public HTTPS callback; verification debt), API-key modal fallback stored
  encrypted per subscriber (write-only, masked, redacted from logs, unlink).
  Multiple myfund wallets are supported and aggregated into `#purchased` and
  `#daily` (daily gains/losses summary). Once a private wallet is linked, the
  manual `/purchase` commands stay visible but are obsolete — data comes from
  myfund wallets. Owner's myfund key lives in server env (ADR 0008).
- **Runtime agent model:** one shared stateless pipeline (collect → filter →
  triage → per-subscriber relevance/routing → synthesis). Each subscriber is a
  stored agent profile; no persistent per-user agent process. The major agent
  is the orchestrator. The investor is a build-time review gate on every
  recommendation template/rule plus runtime analysis prompts fed only
  prefiltered per-subscriber context, each output carrying rationale and a
  downside statement. Every LLM call is logged per subscriber/channel/cost.
- **Public web:** unchanged from ADR 0003 — sanitized showcase only, backed by
  a separate read model that cannot reach strategy/holdings data.

## Consequences

- One shared collection corpus keeps token/fetch economics viable as subscribers
  grow; per-subscriber work is filtering/profiling, not duplicate ingestion.
- Discord private channels are permission-overwrite channels, not encrypted
  messages: nothing secret may be posted in channel text. API keys only via the
  dedicated modal path; OAuth tokens stored server-side encrypted.
- Discord caps a server at 500 channels: 8 private channels/subscriber ≈ 60
  subscribers before a threads-based fallback is needed.
- Public HTTPS (#48) blocks live interaction testing until done; myfund public
  portfolio data (#46) blocks `#investors` data until the subscription path is
  verified.
- More moving parts than a personal tool (provisioning, multi-tenant schema);
  accepted deliberately ("multi-tenant from day 1").

## Rejected alternatives

- **Free-text chat via Gateway websocket** — needs a persistent socket /
  message-content intent, unreliable under Passenger shared hosting.
- **REST polling of chat channels** — latency plus polling/rate-limit cost;
  superseded by slash-command interactions.
- **Keeping the admin web panel** — removed by ADR 0008; subscriber config
  belongs where subscribers already are (Discord).
- **Per-user persistent agent processes** — duplicate spend, breaks the token
  economy invariant; profiles on one pipeline replace them.
- **Per-subscriber isolated fetches** — redundant network/token cost; shared
  fetch + per-user views chosen instead.
- **Subscriber-supplied arbitrary URLs** — self-serve source pollution;
  owner-approval via `#requests` required.
- **Separate `#watched` channel** — non-owned tracked symbols route into their
  asset-class channels (`#stocks`/`#etfs`/`#bonds`); `#purchased` covers
  ownership.
