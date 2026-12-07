"""Browser consent / grant management and confidential back-channel token exchange."""

import json
import re
import uuid
from time import time
from types import SimpleNamespace
from urllib.parse import urlencode

from django.core import signing
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt, csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST
from oauthlib.common import add_params_to_uri
from oauthlib.oauth2.rfc6749.errors import OAuth2Error

from chatballs.identity.audit import record_audit_event
from chatballs.identity.models import OrganizationMembership
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import (
    CONTEXT_AGE,
    REFRESH_TOKEN,
    SUPPORTED_SCOPES,
    VERIFIER,
    enabled,
    session_fingerprint,
    valid_membership,
    valid_personal_session,
)
from chatballs.identity.operator_oauth.protocol import OperatorValidator, create_server
from chatballs.identity.operator_oauth.queries import current_grants
from chatballs.identity.operator_oauth.revocation import revoke_family
from chatballs.identity.operator_oauth.rotation import OPERATION
from chatballs.tenancy.database import tenant_atomic
from chatballs.tenancy.lookup import organization_by_public_id

AUTH_FIELDS = frozenset({"client_id", "redirect_uri", "response_type", "scope", "state",
                         "code_challenge", "code_challenge_method"})
TOKEN_FIELDS = frozenset({"grant_type", "code", "redirect_uri", "code_verifier"})
REFRESH_FIELDS = frozenset({"grant_type", "refresh_token"})
SIGNING_SALT = "chatballs.operator-oauth.consent.v2"
AUTH_URI = "https://operator-oauth.invalid/authorize"
TOKEN_URI = "https://operator-oauth.invalid/token"


def _protect(response, *, browser_form=False):
    response["Cache-Control"] = "no-store"
    # A same-origin form must retain its Origin so Django can enforce CSRF.
    response["Referrer-Policy"] = "same-origin" if browser_form else "no-referrer"
    return response


def _rate_limited(request, organization):
    # REMOTE_ADDR is the peer observed by the deployment. Do not trust caller-supplied forwarding headers.
    peer = str(request.META.get("REMOTE_ADDR", ""))[:64]
    bucket = session_fingerprint(f"{organization.pk}:{peer}:{int(time()) // 60}")
    key = f"operator-oauth-token-rate:{bucket}"
    if cache.add(key, 1, timeout=65):
        return False
    try:
        return cache.incr(key) > 120
    except ValueError:
        # A concurrent expiration must never send credentials to an unconstrained path.
        return True


def _organization(request, public_id):
    if not enabled() or not request.is_secure():
        raise Http404
    organization = organization_by_public_id(public_id)
    if organization is None:
        raise Http404
    return organization


def _browser_member(request, organization):
    if not request.user.is_authenticated or not request.session.session_key:
        return None
    return (OrganizationMembership.objects.select_related("user")
            .filter(organization=organization, user=request.user, blocked_at__isnull=True,
                    dismissed_at__isnull=True).first())


def _exact_values(query, keys):
    if query.keys() != keys or any(len(values) != 1 for _, values in query.lists()):
        return None
    return query.dict()


def _json(request):
    return request.headers.get("Accept") == "application/json"


def _browser_action(request, keys):
    if request.GET:
        raise signing.BadSignature
    if _json(request):
        if request.content_type != "application/json" or len(request.body) > 8192:
            raise signing.BadSignature
        try:
            values = json.loads(request.body)
        except (ValueError, UnicodeDecodeError) as error:
            raise signing.BadSignature from error
        if not isinstance(values, dict) or set(values) != keys or not all(isinstance(v, str) for v in values.values()):
            raise signing.BadSignature
        return values
    fields = keys | {"csrfmiddlewaretoken"} if "csrfmiddlewaretoken" in request.POST else keys
    values = _exact_values(request.POST, fields)
    if values is None:
        raise signing.BadSignature
    return values


def _credentials(request, organization):
    if request.method == "GET":
        values = _exact_values(request.GET, AUTH_FIELDS)
        return values, str(uuid.uuid4()), None, None
    values = _browser_action(request, {"consent", "decision"})
    nonce_data = signing.loads(values["consent"], salt=SIGNING_SALT, max_age=CONTEXT_AGE)
    if (nonce_data["session"] != session_fingerprint(request.session.session_key)
            or nonce_data["organization"] != str(organization.public_id)
            or nonce_data["user"] != request.user.pk or values["decision"] not in {"allow", "deny"}):
        raise signing.BadSignature
    return nonce_data["params"], nonce_data["nonce"], nonce_data["revision"], values["decision"]


def _audit(request, organization, client_id, scopes, action):
    record_audit_event(
        action="identity.operator_oauth_" + action, organization=organization, actor=request.user,
        object_type="OperatorOAuthClient", object_id=str(client_id),
        payload={"scopes": scopes}, request=request,
    )


def _reauthentication_required(request):
    if _json(request):
        return _protect(JsonResponse({"error": "authentication_required"}, status=401))
    return _protect(render(request, "operator_oauth/consent.html", {"login_required": True}, status=401))


@ensure_csrf_cookie
@csrf_protect
@require_http_methods(["GET", "POST"])
def authorize(request, organization_id):
    organization = _organization(request, organization_id)
    with tenant_atomic(organization.pk):
        member = _browser_member(request, organization)
        session_valid = member is not None and valid_personal_session(member, request.session)
        if request.method == "POST" and not session_valid:
            return _reauthentication_required(request)
        try:
            values, nonce, revision, decision = _credentials(request, organization)
            if not values or any(len(value) > 512 for value in values.values()):
                raise ValueError
            uri = AUTH_URI + "?" + urlencode(values)
            # For GET, establish that a real, enabled application requested the exact
            # callback before inviting the browser to enter its credentials.
            consent_context = (member, request.session.session_key, nonce) if session_valid else None
            validator = OperatorValidator(organization.pk, consent=consent_context)
            server = create_server(validator)
            scopes, context = server.validate_authorization_request(uri)
            client = context["request"].client
            if (len(scopes) != len(set(scopes)) or not set(scopes).issubset(SUPPORTED_SCOPES)
                    or (revision is not None and revision != client.revision)):
                return _protect(HttpResponse(status=403))
            if not session_valid:
                return _reauthentication_required(request)
            if not valid_membership(member, scopes):
                return _protect(HttpResponse(status=403))
        except (signing.BadSignature, OAuth2Error, ValueError):
            return _protect(HttpResponse(status=400))

        if request.method == "GET":
            consent = signing.dumps(
                {"params": values, "nonce": nonce, "organization": str(organization.public_id),
                 "user": request.user.pk, "revision": client.revision,
                 "session": session_fingerprint(request.session.session_key)},
                salt=SIGNING_SALT,
            )
            if _json(request):
                return _protect(JsonResponse({
                    "application": client.label, "organization": organization.name, "scopes": scopes,
                    "consent": consent, "callback": values["redirect_uri"],
                    "operator": {"name": member.user.full_name, "email": member.user.email},
                }), browser_form=True)
            return _protect(render(request, "operator_oauth/consent.html", {
                "application": client, "organization": organization, "scopes": scopes,
                "consent": consent, "callback": values["redirect_uri"],
            }), browser_form=True)

        if not cache.add(f"operator-oauth-consent:{nonce}", 1, timeout=CONTEXT_AGE):
            return _protect(HttpResponse(status=400))
        if decision == "deny":
            location = add_params_to_uri(values["redirect_uri"], [("error", "access_denied"), ("state", values["state"])])
            return _continue(request, location)
        try:
            with transaction.atomic():
                headers, _, status = server.create_authorization_response(uri, scopes=scopes)
                _audit(request, organization, client.public_id, scopes, "consented")
        except IntegrityError:
            return _protect(HttpResponse(status=400))
        if status != 302 or not headers.get("Location", "").startswith(values["redirect_uri"] + "?"):
            return _protect(HttpResponse(status=400))
        return _continue(request, headers["Location"])


def _continue(request, location):
    # Keep form-action 'self'. The explicit top-level link is not a form redirect.
    if _json(request):
        return _protect(JsonResponse({"callback": location}))
    return _protect(render(request, "operator_oauth/continue.html", {"callback": location}))


@require_http_methods(["GET"])
def configuration(request, organization_id):
    organization = _organization(request, organization_id)
    if request.GET or request.COOKIES or request.headers.get("Origin"):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    if _rate_limited(request, organization):
        return _protect(JsonResponse({"error": "temporarily_unavailable"}, status=429, headers={"Retry-After": "60"}))
    with tenant_atomic(organization.pk):
        credentials = SimpleNamespace(headers={"Authorization": request.headers.get("Authorization", "")})
        if not OperatorValidator(organization.pk).authenticate_client(credentials):
            return _protect(JsonResponse({"error": "invalid_client"}, status=401))
        client = credentials.client
        return _protect(JsonResponse({
            "protocol": "operator-oauth/1.2",
            "refresh_recovery": True,
            "token_revocation": True,
            "organization_id": str(organization.public_id),
            "client_id": str(client.public_id),
            "redirect_uris": client.redirect_uris,
            "scopes": client.scopes,
        }))


@csrf_exempt
@require_POST
def exchange(request, organization_id):
    organization = _organization(request, organization_id)
    if (request.content_type != "application/x-www-form-urlencoded" or request.GET or request.COOKIES
            or request.headers.get("Origin") or len(request.body) > 4096):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    if _rate_limited(request, organization):
        return _protect(JsonResponse({"error": "temporarily_unavailable"}, status=429, headers={"Retry-After": "60"}))
    grant_type = request.POST.get("grant_type")
    if grant_type == "authorization_code":
        values = _exact_values(request.POST, TOKEN_FIELDS)
        valid = (values and len(values["redirect_uri"]) <= 512
                 and re.fullmatch(r"[a-zA-Z0-9]{30}", values["code"])
                 and VERIFIER.fullmatch(values["code_verifier"]))
    elif grant_type == "refresh_token":
        values = _exact_values(request.POST, REFRESH_FIELDS)
        valid = values and REFRESH_TOKEN.fullmatch(values["refresh_token"])
    else:
        return _protect(JsonResponse({"error": "unsupported_grant_type"}, status=400))
    operation = request.headers.get("Idempotency-Key")
    if operation is not None and (grant_type != "refresh_token" or not OPERATION.fullmatch(operation)):
        valid = False
    if not valid:
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    with tenant_atomic(organization.pk):
        validator = OperatorValidator(organization.pk, operation=operation)
        server = create_server(validator)
        headers, body, status = server.create_token_response(
            TOKEN_URI, http_method="POST", body=urlencode(values),
            headers={"Authorization": request.headers.get("Authorization", "")},
        )
        if validator.recovered is not None:
            headers, body, status = {"Content-Type": "application/json"}, json.dumps(validator.recovered), 200
        if validator.grant_failure == "revoked" and status == 400:
            payload = json.loads(body)
            if payload.get("error") == "invalid_grant":
                body = json.dumps({**payload, "grant_status": "revoked"})
        if status == 200:
            grant = validator.receipt
            payload = json.loads(body)
            payload["durable_grant"] = bool(grant.security_stamp)
            payload["operator"] = {
                "organization_id": str(organization.public_id),
                "client_id": str(grant.client.public_id),
                "user_id": str(grant.membership.user_id),
                "membership_id": str(grant.membership_id),
            }
            if grant_type == "authorization_code":
                # Display only, never identity keys. Existing clients can ignore
                # these optional labels; do not send email or new permissions.
                payload["operator_display"] = {
                    "name": grant.membership.user.full_name,
                    "organization": organization.name,
                }
            body = json.dumps(payload)
        return _protect(HttpResponse(body, status=status, headers=headers))


@csrf_protect
@require_http_methods(["GET", "POST"])
def permissions(request, organization_id):
    organization = _organization(request, organization_id)
    with tenant_atomic(organization.pk):
        member = _browser_member(request, organization)
        if member is None or not valid_personal_session(member, request.session):
            raise Http404
        grants = OperatorOAuthGrant.objects.filter(
            organization=organization, membership=member, revoked=False, client__enabled=True,
        )
        if request.method == "POST":
            try:
                values = _browser_action(request, {"application"})
                public_id = uuid.UUID(values["application"])
            except (signing.BadSignature, ValueError):
                return _protect(HttpResponse(status=400))
            grants.filter(client__public_id=public_id).update(revoked=True)
            _audit(request, organization, public_id, [], "revoked")
            if _json(request):
                return _protect(JsonResponse({}))
            return _protect(HttpResponse(status=303, headers={"Location": request.path}))
        applications = {}
        for grant in current_grants(organization.pk, membership=member):
            public = str(grant.client.public_id)
            if public not in applications:
                applications[public] = {
                    "client__public_id": public, "client__label": grant.client.label,
                    "authorizedAt": grant.authorized_at.isoformat() if grant.authorized_at else None,
                }
        if _json(request):
            return _protect(JsonResponse({"items": [
                {"id": item["client__public_id"], "label": item["client__label"], "authorizedAt": item["authorizedAt"]}
                for item in applications.values()
            ]}))
        return _protect(render(request, "operator_oauth/permissions.html", {
            "organization": organization, "applications": applications.values(),
        }), browser_form=True)


@csrf_exempt
@require_POST
def revoke_token(request, organization_id):
    """Confidential RFC 7009 revocation, with indistinguishable no-op responses."""
    organization = _organization(request, organization_id)
    if (request.content_type != "application/x-www-form-urlencoded" or request.GET or request.COOKIES
            or request.headers.get("Origin") or len(request.body) > 4096):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    fields = {"token"} | ({"token_type_hint"} if "token_type_hint" in request.POST else set())
    values = _exact_values(request.POST, fields)
    if not values or not re.fullmatch(r"[a-zA-Z0-9_]{1,128}", values["token"]):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    if _rate_limited(request, organization):
        return _protect(JsonResponse({"error": "temporarily_unavailable"}, status=429, headers={"Retry-After": "60"}))
    with tenant_atomic(organization.pk):
        validator = OperatorValidator(organization.pk)
        credentials = SimpleNamespace(headers={"Authorization": request.headers.get("Authorization", "")})
        if not validator.authenticate_client(credentials):
            return _protect(JsonResponse({"error": "invalid_client"}, status=401))
        revoke_family(validator, credentials.client, values["token"])
    return _protect(HttpResponse(status=200))
