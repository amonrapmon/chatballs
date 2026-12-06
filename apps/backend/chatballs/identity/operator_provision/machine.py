"""Trusted installation provisioning, with a bounded promotion receipt."""

from datetime import timedelta
from functools import wraps
from secrets import token_urlsafe
from urllib.parse import urlsplit
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from chatballs.identity.audit import record_audit_event
from chatballs.identity.crypto import decrypt_secret, encrypt_secret
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorProvisionRequest
from chatballs.identity.operator_oauth.policy import (
    CHALLENGE,
    READ,
    STATE,
    SUPPORTED_SCOPES,
    allowed_callback,
)
from chatballs.identity.operator_oauth.protocol import digest
from chatballs.identity.operator_oauth.views import _protect
from chatballs.identity.operator_provision.browser import eligible
from chatballs.identity.operator_provision.security import (
    CODE,
    COMPANY,
    HOST,
    data,
    locked_trust,
    uuid,
    verifies,
)
from chatballs.tenancy.database import tenant_atomic


def failure(error, status):
    return _protect(JsonResponse({"error": error}, status=status))


def machine_endpoint(fn):
    @csrf_exempt
    @require_POST
    @wraps(fn)
    def checked(request):
        try:
            with transaction.atomic():
                trust, status = locked_trust(request)
                if not trust:
                    return failure("rate_limited" if status == 429 else "invalid_client", status)
                return fn(request, trust)
        except ValidationError:
            return failure("invalid_request", 400)
        except IntegrityError:
            # The DB enforces unique managed installation / company even across tenants.
            return failure("configuration_conflict", 409)
    return checked


@machine_endpoint
def start(request, trust):
    values = data(request, {"company_id", "host_key", "state", "code_challenge", "scopes"})
    for key, pattern in (("company_id", COMPANY), ("host_key", HOST), ("state", STATE), ("code_challenge", CHALLENGE)):
        if not isinstance(values[key], str) or not pattern.fullmatch(values[key]):
            raise ValidationError("invalid request")
    scopes = values["scopes"]
    if (not isinstance(scopes, list) or not 1 <= len(scopes) <= len(SUPPORTED_SCOPES)
            or not all(isinstance(s, str) and s in SUPPORTED_SCOPES for s in scopes)
            or len(set(scopes)) != len(scopes) or READ not in scopes):
        raise ValidationError("invalid scopes")
    parsed = urlsplit(trust.callback)
    callback = allowed_callback(f"https://{parsed.netloc}/api/chats/{values['company_id']}/oauth/callback/{values['host_key']}")
    now = timezone.now()
    # No disabled client rows are created in the receipt phase. Erase expired
    # state/session/secret receipts opportunistically, bounded to this trust.
    expired = list(OperatorProvisionRequest.objects.filter(installation=trust, expires_at__lte=now)
                   .values_list("pk", flat=True)[:100])
    if expired:
        OperatorProvisionRequest.objects.filter(installation=trust, pk__in=expired).delete()
    if OperatorProvisionRequest.objects.filter(installation=trust, expires_at__gt=now).count() >= 100:
        return failure("rate_limited", 429)
    attempt = OperatorProvisionRequest.objects.create(
        installation=trust, revision=trust.revision, expires_at=now + timedelta(minutes=10),
        company_id=values["company_id"], operator_callback=callback, state=values["state"],
        pkce_challenge=values["code_challenge"], scopes=sorted(scopes),
    )
    return _protect(JsonResponse({"request_id": str(attempt.pk),
                                  "authorization_path": f"/operator-provision/{attempt.pk}/consent/"}, status=201))


def _locked(trust, verifier, **filters):
    row = (OperatorProvisionRequest.objects.select_for_update()
           .filter(installation=trust, revision=trust.revision, expires_at__gt=timezone.now(), **filters).first())
    return row if row and verifies(verifier, row.pkce_challenge) else None


def _live_member(attempt):
    key = decrypt_secret(attempt.authorize_session)
    backing = Session.objects.filter(session_key=key, expire_date__gt=timezone.now()).first() if key else None
    if backing:
        return eligible(attempt.organization_id, attempt.membership_id, backing.get_decoded())
    return None


def _conflict(attempt):
    # Existing manual configuration is never stolen or modified.
    current = OperatorOAuthClient.objects.filter(organization_id=attempt.organization_id)
    return (current.filter(redirect_uris__contains=[attempt.operator_callback]).exists()
            or current.filter(provision_installation=attempt.installation, provision_company=attempt.company_id).exists())


@machine_endpoint
def redeem(request, trust):
    values = data(request, {"code", "code_verifier"})
    if not isinstance(values["code"], str) or not CODE.fullmatch(values["code"]):
        raise ValidationError("invalid code")
    attempt = _locked(trust, values["code_verifier"], code_digest=digest(values["code"]), phase__in=("code", "prepared"))
    if attempt is None:
        return failure("invalid_grant", 400)
    with tenant_atomic(attempt.organization_id):
        member = _live_member(attempt)
        if not member:
            return failure("access_denied", 403)
        if _conflict(attempt):
            return failure("configuration_conflict", 409)
        if attempt.phase == "code":
            secret = token_urlsafe(32)
            attempt.phase = "prepared"
            attempt.expires_at = timezone.now() + timedelta(minutes=5)
            attempt.reserved_client_id = uuid4()
            attempt.reserved_secret = encrypt_secret(secret)
            attempt.save(update_fields=["phase", "expires_at", "reserved_client_id", "reserved_secret"])
        else:
            secret = decrypt_secret(attempt.reserved_secret)
            if not secret:
                return failure("temporarily_unavailable", 503)
        return _protect(JsonResponse({
            "request_id": str(attempt.pk),
            "organization_id": str(member.organization.public_id),
            "client_id": str(attempt.reserved_client_id),
            "client_secret": secret,
            "redirect_uri": attempt.operator_callback,
            "scopes": attempt.scopes,
        }))


@machine_endpoint
def activate(request, trust):
    values = data(request, {"request_id", "code_verifier"})
    attempt = _locked(trust, values["code_verifier"], pk=uuid(values["request_id"]), phase__in=("prepared", "active"))
    if attempt is None:
        return failure("invalid_grant", 400)
    with tenant_atomic(attempt.organization_id):
        if attempt.phase == "active":
            live = OperatorOAuthClient.objects.filter(organization_id=attempt.organization_id,
                                                      public_id=attempt.reserved_client_id,
                                                      provision_installation=trust, enabled=True).exists()
            return _protect(JsonResponse({"request_id": str(attempt.pk), "active": True})) if live else failure("integration_disabled", 409)
        member = _live_member(attempt)
        if not member:
            return failure("access_denied", 403)
        if _conflict(attempt):
            return failure("configuration_conflict", 409)
        secret = decrypt_secret(attempt.reserved_secret)
        if not secret:
            return failure("temporarily_unavailable", 503)
        OperatorOAuthClient.objects.create(
            organization_id=attempt.organization_id, public_id=attempt.reserved_client_id,
            label=trust.label, secret_hash=make_password(secret), redirect_uris=[attempt.operator_callback],
            scopes=attempt.scopes, enabled=True, provision_installation=trust, provision_company=attempt.company_id,
        )
        record_audit_event(action="identity.operator_oauth_client_register", organization=member.organization,
                           actor=member.user, object_type="OperatorOAuthClient", object_id=str(attempt.reserved_client_id))
        attempt.phase = "active"
        attempt.reserved_secret = ""
        attempt.authorize_session = ""
        attempt.code_digest = None
        attempt.state = ""
        attempt.expires_at = timezone.now() + timedelta(minutes=5)
        attempt.save(update_fields=["phase", "reserved_secret", "authorize_session", "code_digest", "state", "expires_at"])
    return _protect(JsonResponse({"request_id": str(attempt.pk), "active": True}))
