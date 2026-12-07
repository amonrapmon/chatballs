# Operator OAuth RC2: durable grants

New explicit consent authorizes an operator application for one account and
organization. The native session, exact callback, single-use authorization code
and PKCE S256 are still required during consent and exchange. Logout is not
revocation. Existing session-bound grants have their original bounds and are
never promoted by migration. Confidential clients should check
`refresh_recovery` and `token_revocation` in configuration and `durable_grant` in the token result.

- Access token TTL is at most 300 seconds. A durable grant expires after
  `CHATBALLS_OPERATOR_OAUTH_IDLE_SECONDS` without a successful rotation
  (default 7,776,000 seconds / 90 days). The absolute deadline is
  `CHATBALLS_OPERATOR_OAUTH_ABSOLUTE_SECONDS` from explicit consent
  (default 0, unset). Both are passed through to the existing Docker Compose app.
  Restarts must preserve the instance signing key. Changing it invalidates grants.
- DB-maintained epochs fence password changes, account deactivation,
  block/reinstatement, dismissal and critical TOTP changes, even when values
  are restored. Per-operation role, scope, trust, and tenant visibility checks still apply.
  Native administrative changes that rotate or disable a client increment its revision.
- Durable refresh tokens authenticate their grant ID and rotation generation
  with a domain-separated, truncated 128-bit HMAC bound to organization and
  client. Old authenticated generations remain recognizable even without an
  old receipt. Future generations and invalid signatures do not revoke anything.
  The family row lock and runtime RLS remain mandatory.
- A confidential client must durably establish a high-entropy operation identifier
  before the first attempt, and repeat **that exact** identifier with the same
  token. Only the immediately previous generation and matching operation can
  recover the same successor for at most 7 days, bounded by grant expiry.
  Recovery does not extend idle expiry, reissue an access token, or rotate again.
  Its returned `expires_in` can be zero; the client can immediately rotate
  the returned refresh token under a new operation. A different old operation
  is replay, not an ordinary retry. Beyond the seven-day recovery window a
  genuinely lost committed reply requires fresh consent.
- [RFC 7009](https://www.rfc-editor.org/rfc/rfc7009) revocation is confidential
  and idempotent. Access, refresh and operator sockets lose the family (sockets
  on their existing authorization checkpoints). An authenticated consumed
  refresh is still accepted for family revocation after a competing rotation.
  Unknown or foreign tokens are indistinguishable no-ops.
- Never put operation keys, OAuth URL queries, credentials or raw response
  bodies in logs. Denied/replay/revoke/issue audit is retained; routine
  successful refresh no longer inserts an audit row per rotation.

## Storage and capacity

Assuming eight connected hours on 260 days with a 5-minute rotation, illustrative
upper bounds are 249,600 / 2,496,000 / 24,960,000 refreshes a year for
10 / 100 / 1,000 operators. Durable refresh receipts are **zero**; one family row
holds the current generation and one recovery window. Existing legacy receipts
last only until their bounded family can be pruned. Use
`operator_oauth_client prune <organization-uuid>` under the maintenance role
to delete expired codes/grants, revoked grants and dependent legacy receipts.
Audit retention is the existing installation policy; sizing should count
real login/consent/revocation/API events separately, not treat total audit size
as constant. Existing audit records are not deleted by this release.

The existing 120 requests/minute per organization/peer gate has not been
increased (under the example averages ~2/20/200 refreshes per minute across
the three scales, before other traffic and burst effects). 1,000 continuously
active operators via one peer cannot be certified with this configuration.
Benchmark the actual BFF peer topology, PostgreSQL and confidential credential
hash costs before scaling; do not disable network/credential protection.

## Integration and upstream

No Portal, DKD-specific user schema, transport, or Green Adapter dependency
is added to the OAuth domain. See the [API contract](../../contracts/operator-oauth/openapi.yaml)
and [handoff](operator-oauth-rc2-handoff.md).
