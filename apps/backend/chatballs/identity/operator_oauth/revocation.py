"""Revoke only a family proven by a token and bound to the authenticated client."""

from chatballs.identity.audit import record_audit_event
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant, OperatorOAuthRefresh
from chatballs.identity.operator_oauth.protocol import digest
from chatballs.identity.operator_oauth.rotation import authenticate_refresh


def revoke_family(validator, client, token):
    signed = authenticate_refresh(client, token)
    filters = {"client_id": client.pk, "organization_id": validator.organization_id}
    if signed is not None:
        family, generation = signed
        grant = validator.locked_family(client, family)
        if grant is None or not grant.security_stamp or generation > grant.rotations:
            return
    else:
        token_digest = digest(token)
        family = (OperatorOAuthRefresh.objects.filter(
            organization_id=validator.organization_id, grant__client_id=client.pk, digest=token_digest,
        ).values_list("grant_id", flat=True).first())
        if family is None:
            family = (OperatorOAuthGrant.objects.filter(**filters, token_digest=token_digest)
                      .values_list("pk", flat=True).first())
        grant = validator.locked_family(client, family) if family is not None else None
    if grant is None or grant.revoked or grant.authorized_at is None:
        return
    grant.revoked = True
    grant.save(update_fields=["revoked"])
    record_audit_event(
        action="identity.operator_oauth_client_revoked_grant", actor=grant.membership.user,
        organization=grant.organization, object_type="OperatorOAuthClient", object_id=str(client.public_id),
    )
