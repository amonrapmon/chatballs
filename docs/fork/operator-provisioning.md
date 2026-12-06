# Portal installation trust (Operator OAuth UX v2)

The existing Operator OAuth feature toggle applies. Unconfigured installations
cannot provision anything until their installation administrator registers exact
machine trust. No Portal hostname is built into Chatballs. Existing clients
and per-operator authorization remain unchanged.

## One-time installation configuration

With the installation administrator's normal migration-role management command
environment, run (example hostname only):

```bash
python manage.py operator_provision_trust register \
  --name 'Studio Portal' \
  --callback 'https://portal.example.net/api/chatballs/provision/callback' \
  --secret-file /safe/location/portal-provisioning.secret
```

The command prints the non-secret installation ID and creates a new
mode-0600 file; it never prints the secret. Transfer the ID and secret to the
trusted Portal server's configuration using your normal secret-management
channel. Keep the existing Portal HTTPS host/IP allowlist. Do not copy
credentials to the user's browser, a URL, a Git repository, or an issue.
Verify both reverse proxies redact query strings, Authorization headers,
request/response bodies and debug traces for all OAuth/provisioning routes.

`list` lists installation identity and status without secrets. Use
`rotate --installation-id … --secret-file …` to replace machine credentials.
Rotation invalidates pending receipts but does not interrupt already-activated
Operator OAuth clients. Update the Portal machine credential afterward.
`revoke --installation-id …` permanently disables this trust, clears pending
receipts and causes its managed Operator OAuth clients, refresh and API grants
to fail closed. It does not affect independently configured manual clients.
`prune` removes expired provisioning receipts; there are no provisional
client rows to tear down. Run it under the same role as routine secret cleanup.

## Contract

- `POST /api/v1/operator-provision/requests/`: machine HTTP Basic with
  installation UUID and secret. Exact JSON keys `company_id`, `host_key`,
  `state`, `code_challenge` (S256), `scopes`. Returns
  `{request_id, authorization_path}`; no user session or credentials.
- `/operator-provision/<request_id>/consent/`: native login with the existing
  password/TOTP screens; a current Chatballs organization administrator
  chooses a permitted organization and explicitly grants or denies access.
  Consent is CSRF-protected and bound to the browser account, session,
  request, and installation trust revision. The return destination is only the
  registered callback with `code,state` or `error=access_denied,state`.
- `POST /api/v1/operator-provision/redeem/`: machine Basic and exact JSON
  `{code,code_verifier}`. Single initial code receipt (90 seconds max) can
  return the same encrypted reservation during a five-minute promotion
  window. Returns `{request_id,organization_id,client_id,client_secret,redirect_uri,scopes}`.
  Callback is derived from the registered Portal HTTPS origin and bounded
  company/host path components, not user-supplied. Existing apps and settings
  are never overwritten.
- `POST /api/v1/operator-provision/activate/`: machine Basic and
  `{request_id,code_verifier}` after the Portal persists its disabled
  preconfiguration. Rechecks the original administrator, organization and
  session; creates the active client atomically and erases the stored
  provisioning secret. A bounded confirmation retry returns
  `{request_id,active:true}` without issuing another client or secret.
  Once created, an organization administrator can disable the managed app; its
  redirect, scopes, secret and enabled state cannot be rewritten in the
  normal manual editor. A revoked trust is not reactivated through this API.

Migration additions: `identity.0058_operator_provisioning` and
`tenancy.0098_operator_provision_guards`. Tenant-bound client creation is
subject to the existing forced RLS; the two new machine-control tables are
installation-global, and only the app runtime can read trust and operate on
short-lived receipts. Trust writes require migration administration.
No new services, database, network listener, or background worker.
