# Delegated Operator API (experimental)

Based on Chatballs 1.31.2, commit `0c100fd25aa403d56115dc699fb2e03b5f0302f3`. This is a standalone Chatballs extension; no DKD, API Connector, Green Adapter, Native Mirror, arbitrary platform, or AI-agent scopes are added. It is off by default and not a production-ready rollout.

## Architecture and protocol

- Discovery compared native Django operator sessions, Operator App REST/WS, outbound Service OAuth, API Connector and external AI execution. The latter three authenticate integrations, not employees. Native login remains in Chatballs. Consent reuses its authenticated Django session and requires an explicit recent login. If TOTP is enabled or required, the proof belongs to the session that actually passed native TOTP for the current secret; enrollment alone is not proof.
- Use OAuth 2.0 Authorization Code, exact registered HTTPS callbacks, per-attempt state, PKCE S256 and confidential client via HTTP Basic, per [RFC 6749](https://www.rfc-editor.org/rfc/rfc6749), [RFC 7636](https://www.rfc-editor.org/rfc/rfc7636), [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750), and [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700). OAuthLib implements protocol parsing, code generation, PKCE verification and bearer token emission. Chatballs supplies policy and persistence. The installed OAuthLib wheel uses a BSD license; no OAuth Toolkit/OIDC runtime, frontend dependency or separate authorization service. The browser consent finishes with an explicit HTTPS return link so the original CSP can retain `form-action 'self'`.
- Administrator registration in this draft is a trusted installation command, not open client registration. The organization is part of the authorization/token endpoint, and the same organization is displayed to the employee. Registration is exact and one client belongs to one organization. All requested scopes are explicitly listed on the consent screen; the employee grants the bundle or denies. The front-channel never receives the client secret or access token.
- Authorization codes expire after 60 seconds; opaque access tokens after 300 seconds. No refresh, password or client-credentials grant. Row locks enforce single consumption, and a replay that proves the same client, redirect and verifier revokes the already issued token. Both code and token are stored as SHA-256 digests of high-entropy values, client secrets use Django password hashing; the grant stores only a Fernet-encrypted reference to the source browser session, not a browser cookie in the client or a reusable exported session.
- The API permits exactly the operations below. Every request revalidates the client version, source session, session auth hash, TOTP proof, membership and existing capability under the organization RLS context. Existing access policy filters individual conversations and enforces send permissions; the resource writes as the actual HumanUser. Scope never grants more than current RBAC. New tenant-owned tables are restricted to ordinary app RLS; Platform read access is not granted.
- A server-to-server WSS connection uses this same short-lived bearer **in the Authorization header**. No URL parameters, browser Origin, or cookies are accepted in delegated mode. The normal same-Origin boundary and native cookie path are unchanged. Only inbox/conversation invalidations are consumed; no notifications, calls, presence writes, comments or message text. Grant/visibility are checked before watch and fanout, and idle grants are checked every 10 seconds. Delete the client's stored token on 4403; reconnect only with a valid token, then watch again and refresh REST.

| Scope | Existing capability | Allowed routes |
| --- | --- | --- |
| `conversations:read` | `conversations.view` | GET conversations list and GET messages window |
| `messages:send` | `conversations.operate`, plus object/reply guards | POST messages (same actor, author, statistics, delivery and idempotency as native Operator App) |
| `conversations:realtime` | `conversations.view`, requires read scope, watch visibility through the existing consumer | WSS conversation invalidations only |
| Media | Not offered | Attachment/audio/voice and all other routes remain native-only; separate tenant-safe review required |

## Threat model and deployment gate

| Threat | Control |
| --- | --- |
| Redirect, login CSRF, code interception | Strict literal HTTPS callback without query/fragment; signed, session-bound, expiring consent; native CSRF and session rotation; client validates state; mandatory S256 and client secret |
| Token or actor substitution | Source user from live membership, not input; tenant-relative client, consent, recipient and token; server-only secure transport; no bearer in URL, browser storage, or cookies |
| Cross-tenant/permission drift | RLS + tenant foreign-key guard + normal scoped conversation policy; current membership, role, authenticating session and client revision every time |
| Replay and races | Database lock, single-use consent+code, revoke on fully validated code replay; independently re-check native idempotency for message writes |
| Logs/retention | Credential material not in audit; suppress OAuthLib debug logs; no-store and no-referrer; prune expired receipts. Inspect actual ingress/CDN settings for access/body/header logging before enabling |
| App compromise | Restrict per-org registration and scope, rotate/disable to invalidate version, short TTL and no refresh; no sender-constrained access tokens in this draft |
| Proxy trust | Enable only behind existing hardened HTTPS gateway, which must own the trusted protocol header. Keep external app tokens in its server-side store only; direct backend ingress is not supported |

A transient membership change denies during that state; use explicit revocation or client disable for durable termination. Already authorized in-flight work is not cancellable. Due to periodic revalidation, an idle WSS close is bounded by the check cadence plus datastore latency. Realtime exposes the same content-free organization inbox activity invalidation as the native integration (not the IDs of inaccessible conversations). Configure rate limits at the gateway; several clients behind one peer share the endpoint limit. Do not expose the experimental flag while these operational controls are unreviewed.

## Integrator quick start (synthetic / staging only)

1. Migrate existing Chatballs normally and enable `CHATBALLS_OPERATOR_OAUTH=true` only on Operator App in the isolated lab. Enable TLS. Register a confidential app under the **migration** DB role:
   ```sh
   CHATBALLS_DB_ROLE=migration python manage.py operator_oauth_client register ORG_UUID \
     --name 'Lab Operator' --redirect https://operator-client.example/callback \
     --scope conversations:read --scope messages:send --scope conversations:realtime \
     --secret-file /safe/local/lab-operator.secret
   ```
   The command outputs the client ID, not the secret. Pass the new mode-0600 file through your normal secret manager. `rotate` / `disable` require `--client-id`; rotation also requires a fresh `--secret-file`. To edit the callback/scope allowlist, register a replacement and disable the old record. `prune ORG_UUID` deletes expired receipts.
2. External BFF generates and stores fresh state and a PKCE verifier (43–128 unreserved characters). Send the browser to the org authorize endpoint with `response_type=code`, its client ID, exact redirect, scopes, state, SHA-256/base64url challenge and `code_challenge_method=S256`. The user authenticates in Chatballs and confirms the displayed organization/scopes; where login is requested, sign in and reopen the same authorization request. Follow the return link. Check state and the expected issuer in the BFF, and use a distinct callback per authorization server.
3. POST form `grant_type=authorization_code`, code, verifier and exact redirect to the same org token URL; supply Basic client credentials. Do not include an Origin header or any cookie. Store the response only on the server. On a lost exchange response start a new consent rather than retrying the same code.
4. Send `Authorization: Bearer …` only on the allowed Operator API paths. For writes use a stable native `Idempotency-Key` UUID per logical operation and do not assume a 201 means provider delivery. Connect WSS from the BFF, watch the active allowed conversation and refresh REST on invalidations. Use `connections/` with your native browser session to revoke all grants for one application.

Endpoint and payload details: [OpenAPI supplement](../../contracts/operator-oauth/openapi.yaml). Production registration UI and external operator Portal wiring are not part of this draft; there is a basic server-rendered native-session consent and connections/revoke screen. Voice, attachment and arbitrary endpoints remain closed.

## Local validation

Run on a disposable PostgreSQL + pgvector database with normal Chatballs DB roles and Redis. Use the same dependencies as `apps/backend/requirements.txt`. A focused reproducible run provisions synthetic organizations/operators and executes the native session → consent → exchange → REST and ASGI WebSocket tests:

```sh
cd apps/backend
python manage.py migrate --noinput
python manage.py migrate --check
python manage.py makemigrations --check --dry-run
python -m pytest -q --reuse-db chatballs/identity/operator_oauth
```

Include the existing `chatballs/identity/tests.py`, conversation authorization/history/realtime and event-source tests, API Connector contract, Native Mirror contract/visibility, Service OAuth, WS boundary, surface settings and i18n tests for the surrounding regression. New migration files are `identity.0056_operator_oauth` and `tenancy.0095_operator_oauth_guards`. No historical migration is edited.

For the live smoke, run a local TLS ASGI server with the final migrations and runtime app DB role, separate browser and confidential client sessions, and a synthetic Web transport. Register an app with the command above. Complete consent through Chromium, intercept only the test callback, exchange server-side, and open WSS with the bearer header. Watch a synthetic dialogue, send with a UUID idempotency key and verify the actual operator on the message. Confirm the same organization sees the invalidation and another organization is rejected. Revoke in the native browser, verify the HTTP request is denied, the idle socket closes with 4403 and reconnect is refused. No real transport should be configured.

This smoke ran against local Uvicorn HTTPS/WSS, PostgreSQL runtime app role and Redis with two organizations. Chromium exercised the real same-Origin consent form and exact callback; browser registration still uses the trusted CLI rather than an integrated Settings screen. The captured server log contained none of the tested app secret, code, grant or source session identifier. Do not copy these credentials, the fixture DB, or the lab certificate into a repository.

[Consent screen (synthetic)](operator-oauth-evidence/operator-consent.png) · [Connections and revoke screen (synthetic)](operator-oauth-evidence/operator-connections.png).

Before upstream review: review the standalone consent/settings design, enablement and proxy logging with the maintainer; discuss sender-constraining, consent UX and issuer metadata for additional integrations; pin a reviewed interoperability matrix before enabling at any real installation. Keep a separate DKD BFF PR after the protocol is approved; the existing Portal draft is not wired to OAuth and was not changed.
