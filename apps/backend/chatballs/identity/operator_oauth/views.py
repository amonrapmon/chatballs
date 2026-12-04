"""Browser consent / grant management and confidential back-channel token exchange."""

import re
import uuid
from time import time
from urllib.parse import urlencode

from django.core import signing
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from oauthlib.common import add_params_to_uri
from oauthlib.oauth2.rfc6749.errors import OAuth2Error

from chatballs.identity.audit import record_audit_event
from chatballs.identity.models import OrganizationMembership
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import (
    CONTEXT_AGE,
    SUPPORTED_SCOPES,
    VERIFIER,
    enabled,
    session_fingerprint,
    valid_login_data,
    valid_membership,
)
from chatballs.identity.operator_oauth.protocol import OperatorValidator, create_server
from chatballs.tenancy.database import tenant_atomic
from chatballs.tenancy.lookup import organization_by_public_id

AUTH_FIELDS = frozenset({"client_id", "redirect_uri", "response_type", "scope", "state",
                         "code_challenge", "code_challenge_method"})
TOKEN_FIELDS = frozenset({"grant_type", "code", "redirect_uri", "code_verifier"})
SIGNING_SALT = "chatballs.operator-oauth.consent.v1"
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


def _credentials(request, organization):
    if request.method == "GET":
        values = _exact_values(request.GET, AUTH_FIELDS)
        return values, str(uuid.uuid4()), None
    if request.GET or _exact_values(request.POST, {"consent", "decision", "csrfmiddlewaretoken"}) is None:
        raise signing.BadSignature
    nonce_data = signing.loads(request.POST["consent"], salt=SIGNING_SALT, max_age=CONTEXT_AGE)
    if (nonce_data["session"] != session_fingerprint(request.session.session_key)
            or nonce_data["organization"] != str(organization.public_id)
            or nonce_data["user"] != request.user.pk or request.POST["decision"] not in {"allow", "deny"}):
        raise signing.BadSignature
    return nonce_data["params"], nonce_data["nonce"], nonce_data["revision"]


def _audit(request, organization, client_id, scopes, action):
    record_audit_event(
        action="identity.operator_oauth_" + action, organization=organization, actor=request.user,
        object_type="OperatorOAuthClient", object_id=str(client_id),
        payload={"scopes": scopes}, request=request,
    )


@csrf_protect
@require_http_methods(["GET", "POST"])
def authorize(request, organization_id):
    organization = _organization(request, organization_id)
    with tenant_atomic(organization.pk):
        member = _browser_member(request, organization)
        if member is None or not valid_login_data(member, request.session, fresh=True):
            return _protect(render(request, "operator_oauth/consent.html", {"login_required": True}, status=401))
        try:
            values, nonce, revision = _credentials(request, organization)
            if not values or any(len(value) > 512 for value in values.values()):
                raise ValueError
            uri = AUTH_URI + "?" + urlencode(values)
            validator = OperatorValidator(organization.pk, consent=(member, request.session.session_key, nonce))
            server = create_server(validator)
            scopes, context = server.validate_authorization_request(uri)
            client = context["request"].client
            if (not valid_membership(member, scopes) or len(scopes) != len(set(scopes))
                    or not set(scopes).issubset(SUPPORTED_SCOPES) or (revision is not None and revision != client.revision)):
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
            return _protect(render(request, "operator_oauth/consent.html", {
                "application": client, "organization": organization, "scopes": scopes,
                "consent": consent, "callback": values["redirect_uri"],
            }), browser_form=True)

        if not cache.add(f"operator-oauth-consent:{nonce}", 1, timeout=CONTEXT_AGE):
            return _protect(HttpResponse(status=400))
        if request.POST["decision"] == "deny":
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
    return _protect(render(request, "operator_oauth/continue.html", {"callback": location}))


@csrf_exempt
@require_POST
def exchange(request, organization_id):
    organization = _organization(request, organization_id)
    if (request.content_type != "application/x-www-form-urlencoded" or request.GET or request.COOKIES
            or request.headers.get("Origin") or len(request.body) > 4096):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    if _rate_limited(request, organization):
        return _protect(JsonResponse({"error": "temporarily_unavailable"}, status=429, headers={"Retry-After": "60"}))
    values = _exact_values(request.POST, TOKEN_FIELDS)
    if (not values or any(len(value) > 512 for value in values.values())
            or not re.fullmatch(r"[a-zA-Z0-9]{30}", values["code"])
            or not VERIFIER.fullmatch(values["code_verifier"])):
        return _protect(JsonResponse({"error": "invalid_request"}, status=400))
    with tenant_atomic(organization.pk):
        server = create_server(OperatorValidator(organization.pk))
        headers, body, status = server.create_token_response(
            TOKEN_URI, http_method="POST", body=urlencode(values),
            headers={"Authorization": request.headers.get("Authorization", "")},
        )
        return _protect(HttpResponse(body, status=status, headers=headers))


@csrf_protect
@require_http_methods(["GET", "POST"])
def permissions(request, organization_id):
    organization = _organization(request, organization_id)
    with tenant_atomic(organization.pk):
        member = _browser_member(request, organization)
        if member is None or not valid_login_data(member, request.session):
            raise Http404
        grants = OperatorOAuthGrant.objects.filter(
            organization=organization, membership=member, revoked=False, client__enabled=True,
        )
        if request.method == "POST":
            try:
                public_id = uuid.UUID(request.POST.get("application", ""))
            except ValueError:
                return _protect(HttpResponse(status=400))
            grants.filter(client__public_id=public_id).update(revoked=True)
            _audit(request, organization, public_id, [], "revoked")
            return _protect(HttpResponse(status=303, headers={"Location": request.path}))
        applications = (grants.filter(token_expires_at__gt=timezone.now(), client_revision=F("client__revision"))
                        .values("client__public_id", "client__label").order_by("client__label").distinct())
        return _protect(render(request, "operator_oauth/permissions.html", {
            "organization": organization, "applications": applications,
        }), browser_form=True)
