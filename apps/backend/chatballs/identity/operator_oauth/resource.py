"""Attach a verified operator only to a small explicit Operator API surface."""

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, SessionAuthentication

from chatballs.identity.audit import record_audit_event
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import ROUTE_SCOPES, TOKEN, enabled, grant_valid
from chatballs.identity.operator_oauth.protocol import digest


def offered_operator_token(request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if enabled() and scheme.lower() == "bearer" and token.startswith("cbop_"):
        return token
    return None


def live_grant(organization_id, token_digest, scope):
    grant = (OperatorOAuthGrant.objects.select_related("client", "membership__user")
             .filter(organization_id=organization_id, token_digest=token_digest, revoked=False,
                     token_expires_at__gt=timezone.now()).first())
    if grant is not None and scope in grant.scopes and grant_valid(grant):
        return grant
    return None


def resolve_delegated_operator(request, organization, url_name, token):
    scope = ROUTE_SCOPES.get((url_name, request.method))
    if (scope is None or not request.is_secure() or not TOKEN.fullmatch(token)
            or request.user.is_authenticated):
        return None
    grant = live_grant(organization.pk, digest(token), scope)
    if grant is None:
        return None
    request.delegated_operator_grant = grant
    return grant.membership


def audit_delegated_request(request, organization, response):
    grant = request.delegated_operator_grant
    record_audit_event(
        action="identity.operator_oauth_api", actor=grant.membership.user, organization=organization,
        object_type="OperatorOAuthClient", object_id=str(grant.client.public_id),
        payload={"route": request.resolver_match.url_name, "method": request.method, "status": response.status_code},
        request=request,
    )


class DelegatedOperatorAuthentication(BaseAuthentication):
    def authenticate(self, request):
        grant = getattr(request._request, "delegated_operator_grant", None)
        if grant is not None:
            return grant.membership.user, grant
        return None


OPERATOR_AUTHENTICATION = [DelegatedOperatorAuthentication, SessionAuthentication]
