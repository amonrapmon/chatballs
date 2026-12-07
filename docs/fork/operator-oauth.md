# Delegated Operator API (experimental)

Based on Chatballs 1.31.2, commit `0c100fd25aa403d56115dc699fb2e03b5f0302f3`. This is a standalone Chatballs extension; no DKD, API Connector, Green Adapter, Native Mirror, arbitrary platform, or AI-agent scopes are added. It is off by default and not a production-ready rollout.

## Architecture and protocol

- Discovery compared native Django operator sessions, Operator App REST/WS, outbound Service OAuth, API Connector and external AI execution. The latter three authenticate integrations, not employees. Native login remains in Chatballs. Personal consent reuses the active authenticated Django session regardless of when the user signed in; allowing access still requires explicit consent. A password-only native session from before Operator OAuth was enabled needs no OAuth marker. If TOTP is enabled or required, the session must prove it passed native TOTP for the current secret. An account-level TOTP timestamp or enrollment is not proof for that session. An older session without that proof needs one native sign-in; a verified session is not prompted just because it is old.
- Use OAuth 2.0 Authorization Code, exact registered HTTPS callbacks, per-attempt state, PKCE S256 and confidential client via HTTP Basic, per [RFC 6749](https://www.rfc-editor.org/rfc/rfc6749), [RFC 7636](https://www.rfc-editor.org/rfc/rfc7636), [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750), and [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700). OAuthLib implements protocol parsing, code generation, PKCE verification and bearer token emission. Chatballs supplies policy and persistence. The installed OAuthLib wheel uses a BSD license; no OAuth Toolkit/OIDC runtime, frontend dependency or separate authorization service. The browser consent finishes with an explicit HTTPS return link so the original CSP can retain `form-action 'self'`.
- Organization owner/admin registration is available in the native Settings → External applications screen; the trusted installation CLI is also supported. This is not open client registration. The organization is part of the authorization/token endpoint, and the same organization is displayed to the employee. Registration is exact and one client belongs to one organization. All requested scopes are explicitly listed on the consent screen; the employee grants the bundle or denies. The front-channel never receives the client secret or access token.
- Authorization codes expire after 60 seconds. Opaque access tokens live at most five minutes. Refresh tokens rotate on every exchange and require the same confidential client. New authorizations have no absolute or rotation-count deadline; they expire after 90 days without a successful refresh. The native session is verified during consent and code exchange, then the family is bound to the account security fingerprint. Existing session-bound grants keep their original 12-hour maximum, 30-minute inactivity deadline and 256-rotation limit. There is no password or client-credentials grant. PostgreSQL locks the family, records the consumed refresh digest and inserts a successor in a single transaction. A confirmed old refresh replay, or authenticated and PKCE-verified original code replay, revokes the entire family. Only SHA-256 digests of high-entropy code/access/refresh values are stored; client secrets use Django password hashing; the original session locator is Fernet-encrypted and discarded after a new durable grant is exchanged.
- The API permits exactly the operations below. Every request revalidates the client version, current password/TOTP security fingerprint (or live source session for legacy grants), membership and existing capability under the organization RLS context. Existing access policy filters individual conversations and enforces send permissions; the resource writes as the actual HumanUser. Scope never grants more than current RBAC. New tenant-owned tables are restricted to ordinary app RLS; Platform read access is not granted.
- A server-to-server WSS connection uses this same short-lived bearer **in the Authorization header**. No URL parameters, browser Origin, or cookies are accepted in delegated mode. The normal same-Origin boundary and native cookie path are unchanged. Only inbox/conversation invalidations are consumed; no notifications, calls, presence writes, comments or message text. Grant/visibility are checked before watch and fanout, and idle grants are checked every 10 seconds. Successful rotation retires the prior access credential immediately for new work. Open a new socket with the new token and re-subscribe (details below).

| Scope | Existing capability | Allowed routes |
| --- | --- | --- |
| `conversations:read` | `conversations.view` | GET conversations list, GET messages window and same-tenant stored contact avatar (visible conversation required) |
| `messages:send` | `conversations.operate`, plus object/reply guards | POST messages (same actor, author, statistics, delivery and idempotency as native Operator App) |
| `conversations:realtime` | `conversations.view`, requires read scope, watch visibility through the existing consumer | WSS conversation invalidations only |
| Attachments/voice | Not offered | Contact avatars are restricted to the native stored-image endpoint. Attachment/audio/voice and all other media routes remain native-only |

## Threat model and deployment gate

| Threat | Control |
| --- | --- |
| Redirect, login CSRF, code interception | Strict literal HTTPS callback without query/fragment; signed, session-bound, expiring consent; native CSRF and session rotation; client validates state; mandatory S256 and client secret |
| Token or actor substitution | Source user from live membership, not input; tenant-relative client, consent, recipient and token; server-only secure transport; no bearer in URL, browser storage, or cookies |
| Cross-tenant/permission drift | RLS + tenant foreign-key guard + normal scoped conversation policy; current membership, role, security fingerprint (legacy authenticating session) and client revision every time |
| Replay and races | Database family lock and unique unspent receipt, single-use consent/code/refresh, revoke family on fully validated code or refresh replay; native message idempotency remains separate |
| Logs/retention | Credential material not in audit; suppress OAuthLib debug logs; no-store and no-referrer; prune expired receipts. Inspect actual ingress/CDN settings for access/body/header logging before enabling |
| App compromise | Restrict per-org registration and scope, rotate/disable to invalidate version, short TTL, bounded same-client rotation and no restoration of a spent token; no sender-constrained access tokens in this draft |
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
   The command outputs the client ID, not the secret. Pass the new mode-0600 file through your normal secret manager. `rotate` / `disable` require `--client-id`; rotation also requires a fresh `--secret-file`. The native Settings form updates callback/scope configuration and enablement with a revision precondition. A committed change retires all prior authorizations; create a fresh consent afterwards. `prune ORG_UUID` deletes expired receipts.
2. External BFF generates and stores fresh state and a PKCE verifier (43–128 unreserved characters). Send the browser to the native page `/operator-oauth/{organization}/consent/?…` (or the HTML fallback authorize endpoint) with `response_type=code`, its client ID, exact redirect, scopes, state, SHA-256/base64url challenge and `code_challenge_method=S256`. The user authenticates in Chatballs and confirms the displayed organization/scopes; where login is requested, sign in and reopen the same authorization request. Follow the return link. Check state and the expected issuer in the BFF, and use a distinct callback per authorization server.
3. POST form `grant_type=authorization_code`, code, verifier and exact redirect to the same org token URL; supply Basic client credentials. Do not include an Origin header or any cookie. Store the access/refresh pair only on the server. On a lost exchange response start a new consent rather than retrying the same code.
4. Send `Authorization: Bearer …` only on the allowed Operator API paths. For writes use a stable native `Idempotency-Key` UUID per logical operation and do not assume a 201 means provider delivery. Connect WSS from the BFF, watch the active allowed conversation and refresh REST on invalidations. Use `connections/` with your native browser session to revoke all grants for one application.

Endpoint and payload details: [OpenAPI supplement](../../contracts/operator-oauth/openapi.yaml). Native management is in Settings; employee connections and revoke are in Profile. The consent SPA uses the normal Chatballs shell theme and JSON over the same native CSRF/session boundary; the original HTML path still works. External Portal wiring is not part of this draft. Voice, attachment and arbitrary endpoints remain closed.

## Local validation

Run on a disposable PostgreSQL + pgvector database with normal Chatballs DB roles and Redis. Use the same dependencies as `apps/backend/requirements.txt`. A focused reproducible run provisions synthetic organizations/operators and executes the native session → consent → exchange → REST and ASGI WebSocket tests:

```sh
cd apps/backend
python manage.py migrate --noinput
python manage.py migrate --check
python manage.py makemigrations --check --dry-run
python -m pytest -q --reuse-db chatballs/identity/operator_oauth
```

Include the existing `chatballs/identity/tests.py`, conversation authorization/history/realtime and event-source tests, API Connector contract, Native Mirror contract/visibility, Service OAuth, WS boundary, surface settings and i18n tests for the surrounding regression. Subsequent migrations are `identity.0057_operator_oauth_lifecycle` and `tenancy.0096_operator_oauth_lifecycle_guards` / `0097_operator_oauth_client_management`. Existing Draft and main migrations are not edited. A legacy five-minute access grant is not upgraded into a refresh family; obtain consent once after upgrading.

For the live smoke, run a local TLS ASGI server with the final migrations and runtime app DB role, separate browser and confidential client sessions, and a synthetic Web transport. Register an app with the command above. Complete consent through Chromium, intercept only the test callback, exchange server-side, and open WSS with the bearer header. Watch a synthetic dialogue, send with a UUID idempotency key and verify the actual operator on the message. Confirm the same organization sees the invalidation and another organization is rejected. Revoke in the native browser, verify the HTTP request is denied, the idle socket closes with 4403 and reconnect is refused. No real transport should be configured.

This smoke ran against local Uvicorn HTTPS/WSS, PostgreSQL runtime app role and Redis with two organizations. Chromium exercised the real same-Origin consent form and exact callback; browser management also exposes create/rotate/configure/disable and scoped grant revocation. The captured server log contained none of the tested app secret, code, grant or source session identifier. Do not copy these credentials, the fixture DB, or the lab certificate into a repository.

[Consent screen (synthetic)](operator-oauth-evidence/operator-consent.png) · [Connections and revoke screen (synthetic)](operator-oauth-evidence/operator-connections.png).

Before upstream review: review the standalone consent/settings design, enablement and proxy logging with the maintainer; discuss sender-constraining, consent UX and issuer metadata for additional integrations; pin a reviewed interoperability matrix before enabling at any real installation. Keep a separate DKD BFF PR after the protocol is approved; the existing Portal draft is not wired to OAuth and was not changed.


## BFF refresh and reconnect

For durable authorizations the BFF stores one encrypted token pair per company/account/application, independently of any browser session. Keep OAuth state/PKCE and the callback bound to the initiating authenticated session. Every API and WebSocket request still requires its own live Portal session and current permissions. Disconnect is an account-level action, not browser logout. See [RC2 release gates](operator-oauth-durable-grants.md); the historical smoke evidence below is from RC1, not a verification of RC2.

1. Keep one encrypted pair per consented app/operator/organization. Protect the client secret independently (e.g. managed secrets). Do not use the browser, URLs, frontend logs, or analytics for either credential. Track token generation and local expiry with a clock margin and verify the source organization and expected issuer from the original OAuth flow.
2. On demand when a request is about to expire, take a **distributed, exclusive lock** keyed by that authorization family (database transaction or fenced lease). Under the lock reread the stored pair: if a newer generation already refreshed, use it. Otherwise make one confidential `POST token/` with form fields `grant_type=refresh_token` and `refresh_token` and persist the replacement pair atomically with a compare-and-swap on the generation. Do not send a scope or log the exchange. A normal idle client should not send blind keepalive refresh requests.
3. On explicit `invalid_grant` or **ambiguous timeout/lost response**, fail closed. Mark the pair unusable and require a new consent; do not retry an uncertain refresh. Once the server accepted the request the previous token is spent, and resubmitting it is intentionally treated as a security event and kills the family. For `429` rate-limit responses the endpoint has not consumed the token; back off using Retry-After under the same lock while within the active period. No network/client retries around the token POST.
4. A new generation retires the old access token and socket. Open WSS using the new Authorization header, no query string, then send `{"type":"watch","conversationId":…}` if the dialog is still selected. Wait for the `watching` acknowledgment and fetch the inbox window and selected conversation messages via REST. Apply updates by ID, reconcile filters/removals from server state, and refetch after each subsequent invalidation. Do not use WebSocket as history. Handle 4403 by checking the stored generation first; after revoke or family expiry, stop reconnect loops. Operations already authorized before a credential change are not transactional with that change.
5. The backend performs one current grant/security/capability check for each relevant event; conversation watch checks also verify visibility. Idle sockets revalidate every 10 seconds. There is no cross-event authorization cache to conceal revocations. Before rollout, benchmark refresh contention and active idle sockets against production-like PG/Redis sizing, set peer rate limits, and schedule pruning as the privileged maintenance role. Prune removes expired families and cascades their receipts; unexpired used receipts must remain for replay detection.

Example state machine (BFF pseudocode; `vault` encrypts at rest; the lock fences across processes):

```text
with_fenced_lock(family_id):
    current = vault.read(family_id)
    if current.generation > request.generation and current.access_is_valid():
        return current.access
    if current.is_uncertain_or_revoked:
        require_new_consent()
    try:
        replacement = exchange_once(client_secret, current.refresh)
        vault.compare_and_swap(family_id, current.generation, replacement)
    except timeout_or_ambiguous_commit:
        vault.mark_uncertain(family_id, current.generation)
        require_new_consent()
    finally:
        discard_plaintext_from_request_context()
```

The same fencing must cover storage errors after successful exchange. A worker that loses the lock must not start another refresh. When restarting after a crash with a refresh marked in flight, treat it as uncertain. Never send the stored refresh token in response to a frontend API call.

## Lifecycle verification and remaining gates

- Targeted backend regression covers native sessions and TOTP, OAuth grant/replay/rotation, multiple concurrent exchanges, live role and organization fences, operator author/reply statistics, the native APIs, API Connector and Native Mirror. The accelerated shift test performs 24 rotations across ten hours of simulated time, observes source and family bounds, and refuses use at expiry.
- PostgreSQL grants and RLS limit both new tables and manager updates to the existing native app role + tenant. The app role can write only the intended mutable credential/config columns at runtime. The Platform and Admin surfaces do not expose Operator OAuth routes. Neither bearer credentials nor ordinary employees may call native management endpoints.
- Compared first authorization, refresh, code/refresh replay, source-session logout, TOTP/membership/role changes, and client revision changes. Operator/admin revocation, disablement and secret rotation take effect for new requests; the socket watchdog plus event/write checks clear live access. Delegated sockets reject binary/oversized frames separately from native sockets.
- Raw credentials are withheld from lists/audit, returned with no-store only at the two intended boundaries (one-time manager display and confidential exchange), and scrubbed from the local server-log verification. Production deployment must independently verify proxy/body/header/callback logs, trusted proxy/TLS, credential storage, pruning and load tests. Do not rely on the lab log scan as a guarantee for other deployment loggers.
- The existing security model is unchanged for native sessions. Native consent/profile and management interfaces use the existing frontend CSP and server CSRF enforcement. The role and flag have server-side checks rather than relying on hiding a menu item.
- No DKD BFF, media, calling, sender-constrained access tokens, or arbitrary Operator API expansion is shipped. Runtime installer upgrades, CI checks and upstream review are separate from enabling the flag.

Chromium, 1440×900 and 390×844, native Russian/English and light/dark:
[desktop settings](operator-oauth-evidence/lifecycle/settings-desktop-light.png) ·
[mobile settings](operator-oauth-evidence/lifecycle/settings-mobile-dark.png) ·
[desktop consent](operator-oauth-evidence/lifecycle/consent-desktop-light.png) ·
[mobile consent](operator-oauth-evidence/lifecycle/consent-mobile-dark.png) ·
[employee connections](operator-oauth-evidence/lifecycle/connections-desktop-light.png).

The browser smoke used a real local Operator App and two role-specific native sessions, not mocked API responses. It covered administrator creation, one-time secret rotation, disablement, employee denial, consent and employee revoke. The separate real HTTPS/WSS smoke covered refresh, closing the retired socket, fresh watch acknowledgement, REST reconciliation, actual native author and post-revoke denial.

### Verified principal in the confidential response

A successful code exchange and every successful refresh include `operator` with
`organization_id`, `client_id`, `user_id`, and `membership_id`. These values
come from the authenticated grant, not the browser callback or request body.
The numeric identifiers are decimal strings, local to the configured Chatballs
installation. Compare all four with a previously approved mapping for that
installation over verified TLS. Never infer a mapping from a matching email,
name, or phone. The field is not an OIDC ID token and must not be used as one.
This adds no scopes or migrations. A client requiring this contract
must refuse a token response that lacks it rather than falling back.

To check compatibility without obtaining a grant, the confidential client can
GET `/api/v1/operator-oauth/{organization}/configuration/` with the same Basic
credentials. The response exposes only its registration and the protocol version
(no operator information); verify the intended exact callback and required scopes.

### Optional Contact Reference capability

Explicitly opt the confidential application and a new operator grant in to
`contacts:reference`. Existing grants are not upgraded or required to change.
Call `GET /api/v1/organizations/{organization}/conversations/{id}/contact-reference/`
with the short-lived Operator bearer. Current native membership and visibility
apply on every call; invisible, missing and merged-away contacts are not disclosed.
Use the pair organization/contact plus the receiving application's trusted
installation identifier for persistence. The API accepts no installation URL.
Never key a business association by phone, display name, provider ID or username.
The response is private, not cacheable, and must not be logged raw.

| Channel | Stable reference | Phone evidence emitted |
|---|---|---|
| Telegram native | Organization + Contact; one identity resolved in this connection | Only new directly shared contacts in a private chat, bound to the sender's numeric ID; normalized international representation; must match current Contact phone |
| MAX native | Organization + Contact | Unknown for vCard or existing share timestamp: the payload handling here does not prove that the attached phone belongs to the sender |
| VK | Organization + Contact | Unknown, no guessing from user ID or username |
| WhatsApp through a connector | Organization + Contact; route identity when available | Unknown: observed phone or a numeric provider ID is not a user-owned verified phone |
| WEB | Organization + Contact | Unknown for a self-reported form |
| API Connector, Gateway, Native Mirror | Organization + Contact | Profile enrichment is observation, not ownership verification |

Migration adds evidence for future trusted Telegram events without backfilling past
records from the mutable Contact field or timestamp. Existing Green Adapter is
unchanged. Provider-specific reference is deliberately withheld in this initial
contract; internal stable Contact IDs suffice for durable mapping.


## RC1: эксплуатационный переключатель

Канонический Compose передаёт `CHATBALLS_OPERATOR_OAUTH` только в
`backend-app` и оставляет его выключенным по умолчанию. Настройки Platform,
worker, хранилища и контрактов транспорта не меняются. Переключатель не
запускает автоматическую миграцию или регистрацию приложения. См.
[порядок backup, запуска и отката](operator-oauth-production-pilot.md).

На точной базе `0c100fd2` в отдельном PostgreSQL 17/pgvector применены
миграции исходного коммита, затем все шесть RC-миграций штатной ролью
migration. Повторный запуск ничего не применил; `makemigrations --check`
чист. Для старого кода на новой схеме прошёл только Django system check,
а не полный тест отката. На PostgreSQL/Redis пройдено 38 OAuth,
Contact Reference, Connector/Mirror и routing тестов; 1 пропущен.
Compose 2.39.4 отрендерил выключенный и включённый варианты, отличие
только в одном параметре `backend-app`. Тесты release Compose:
16 прошли, 1 предусмотренный пропуск. Docker-образы и фактический ingress
на production не проверялись.
