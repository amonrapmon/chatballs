"""One explicit native consent, scoped to the current session and eligible tenant."""

from datetime import timedelta
from secrets import token_urlsafe
from urllib.parse import urlencode

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from chatballs.identity.crypto import encrypt_secret
from chatballs.identity.models import OrganizationMembership
from chatballs.identity.operator_oauth.models import (
    OperatorProvisionRequest,
    TrustedPortalInstallation,
)
from chatballs.identity.operator_oauth.policy import session_fingerprint, valid_login_data
from chatballs.identity.operator_oauth.protocol import digest
from chatballs.identity.operator_oauth.views import _protect
from chatballs.identity.operator_provision.security import (
    data,
    install_lock,
    uuid,
    validate_surface,
)
from chatballs.identity.policy import can_administer_access
from chatballs.tenancy.database import tenant_atomic
from chatballs.tenancy.ingress import membership_routes_for_user
from chatballs.tenancy.lookup import organization_by_public_id

SALT = "chatballs.operator-provision.browser.v1"


def eligible(organization_id, membership_id, session, *, fresh=False):
    membership = (OrganizationMembership.objects.select_related("organization", "user")
                  .filter(organization_id=organization_id, pk=membership_id, blocked_at__isnull=True,
                          dismissed_at__isnull=True).first())
    if (membership and membership.user.is_active and not membership.user.must_change_password
            and can_administer_access(membership) and valid_login_data(membership, session, fresh=fresh)):
        return membership
    return None


def _membership(request, org):
    with tenant_atomic(org.pk):
        candidate = OrganizationMembership.objects.filter(organization=org, user=request.user).first()
        if candidate:
            return eligible(org.pk, candidate.pk, request.session, fresh=True)
    return None


def _preview(request, attempt, trust):
    active = []
    needs_fresh_login = False
    for route in membership_routes_for_user(request.user.pk):
        with tenant_atomic(route.organization_id):
            member = eligible(route.organization_id, route.resource_id, request.session, fresh=True)
            if member:
                active.append({"id": str(member.organization.public_id), "name": member.organization.name})
            elif eligible(route.organization_id, route.resource_id, request.session):
                needs_fresh_login = True
    if not active:
        return _protect(JsonResponse({"error": "authentication_required" if needs_fresh_login else "access_denied"},
                                     status=401 if needs_fresh_login else 403))
    receipt = signing.dumps({
        "attempt": str(attempt.pk), "revision": trust.revision, "user": request.user.pk,
        "session": session_fingerprint(request.session.session_key),
    }, salt=SALT)
    return _protect(JsonResponse({
        "installation": trust.label,
        "account": request.user.full_name or request.user.email,
        "organizations": sorted(active, key=lambda x: (x["name"], x["id"])),
        "callback": trust.callback,
        "scopes": attempt.scopes,
        "consent": receipt,
    }))


@ensure_csrf_cookie
@csrf_protect
@require_http_methods(["GET", "POST"])
def authorize(request, request_id):
    validate_surface(request)
    with transaction.atomic():
        detected = OperatorProvisionRequest.objects.filter(pk=request_id).values_list("installation_id", flat=True).first()
        if not detected:
            raise Http404
        install_lock(detected)
        attempt = (OperatorProvisionRequest.objects.select_for_update()
                   .filter(pk=request_id, phase="browser", expires_at__gt=timezone.now()).first())
        if attempt is None:
            raise Http404
        trust = TrustedPortalInstallation.objects.filter(pk=detected, enabled=True, revision=attempt.revision).first()
        if trust is None:
            raise Http404
        if not request.user.is_authenticated or not request.session.session_key:
            return _protect(JsonResponse({"error": "authentication_required"}, status=401))
        if request.method == "GET":
            return _preview(request, attempt, trust)
        try:
            values = data(request, {"consent", "decision", "organization_id"})
            nonce = signing.loads(values["consent"], salt=SALT, max_age=600) if isinstance(values["consent"], str) else None
            expected = {
                "attempt": str(attempt.pk), "revision": trust.revision, "user": request.user.pk,
                "session": session_fingerprint(request.session.session_key),
            }
            if nonce != expected or values["decision"] not in ("allow", "deny"):
                raise ValidationError("invalid consent")
            organization = organization_by_public_id(uuid(values["organization_id"]))
            member = _membership(request, organization) if organization else None
            if member is None:
                return _protect(JsonResponse({"error": "access_denied"}, status=403))
        except (signing.BadSignature, ValidationError):
            return _protect(JsonResponse({"error": "invalid_request"}, status=400))
        if values["decision"] == "deny":
            attempt.phase = "denied"
            attempt.save(update_fields=["phase"])
            response = {"error": "access_denied", "state": attempt.state}
        else:
            code = token_urlsafe(32)
            attempt.phase = "code"
            attempt.organization_id = organization.pk
            attempt.membership_id = member.pk
            attempt.authorize_session = encrypt_secret(request.session.session_key)
            attempt.code_digest = digest(code)
            attempt.expires_at = min(attempt.expires_at, timezone.now() + timedelta(seconds=90))
            attempt.save(update_fields=["phase", "organization_id", "membership_id", "authorize_session",
                                        "code_digest", "expires_at"])
            response = {"code": code, "state": attempt.state}
        return _protect(JsonResponse({"callback": trust.callback + "?" + urlencode(response)}))
