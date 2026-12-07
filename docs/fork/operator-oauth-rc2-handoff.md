# Operator OAuth RC2 handoff

Companion [DKD Draft #201](https://github.com/amonrapmon/dkd-platform/pull/201).
Use the exact paired commit SHAs and confirm their respective CI jobs. This
branch is a candidate, not deployment authorization.

Additive PostgreSQL migrations: identity 0059/0060 and tenancy 0099/0100.
These add durable security fields, database security-epoch triggers and
column-level rights for the existing RLS-constrained app role. No applied
migration, transport adapter, conversations, organizations, client credentials
or trusted installation data is rewritten. Apply with the existing migration
role; do not widen the runtime grants.

For clean upstream, port the OAuth identity models, router, consent, delegated
scope-to-native-capability adapter, realtime principal and audit integration as a
coherent series; adapt tenancy migration dependencies and application surfaces to
upstream's actual tree. Port generic trust/provisioning separately, without DKD
callback assumptions in the authorization server. The provider-side API contract
and synthetic PostgreSQL/Redis tests must travel with the series. Do not copy
fork-only routing, Green transports, or production runbooks into upstream.
No upstream PR was opened.
