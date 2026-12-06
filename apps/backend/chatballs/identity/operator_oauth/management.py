"""Native management: each operation rechecks the verified tenant and browser actor."""

import json
from secrets import token_urlsafe

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST

from chatballs.i18n import t
from chatballs.identity.audit import record_audit_event
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import (
    READ,
    REALTIME,
    SUPPORTED_SCOPES,
    allowed_callback,
    enabled,
    valid_login_data,
)
from chatballs.identity.operator_oauth.queries import current_grants
from chatballs.identity.operator_oauth.views import _protect
from chatballs.identity.policy import can_administer_access


def _manager(request):
    context = getattr(request, "tenant_context", None)
    if (not enabled() or not request.is_secure() or context is None
            or getattr(request, "delegated_operator_grant", None) is not None
            or not can_administer_access(context.membership)
            or not valid_login_data(context.membership, request.session)):
        raise Http404
    return context


def _data(request, fields):
    if request.content_type != "application/json" or request.GET or len(request.body) > 8192:
        raise ValidationError("bad input")
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError) as error:
        raise ValidationError("bad input") from error
    if not isinstance(data, dict) or set(data) != fields:
        raise ValidationError("bad input")
    return data


def _profile(data):
    label = data["label"]
    redirects = data["redirectUris"]
    scopes = data["scopes"]
    if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 100
            or not isinstance(redirects, list) or not 1 <= len(redirects) <= 10
            or not all(isinstance(uri, str) for uri in redirects)
            or not isinstance(scopes, list) or not 1 <= len(scopes) <= len(SUPPORTED_SCOPES)
            or not all(isinstance(scope, str) and scope in SUPPORTED_SCOPES for scope in scopes)
            or (REALTIME in scopes and READ not in scopes) or type(data["enabled"]) is not bool):
        raise ValidationError("bad input")
    return {
        "label": label.strip(), "redirect_uris": sorted({allowed_callback(uri) for uri in redirects}),
        "scopes": sorted(set(scopes)), "enabled": data["enabled"],
    }


def _error(status=400):
    return _protect(JsonResponse({"detail": t("identity.operator_oauth_invalid" if status == 400
                                            else "identity.operator_oauth_conflict")}, status=status))


def _payload(client):
    return {
        "id": str(client.public_id), "label": client.label, "revision": client.revision,
        "scopes": client.scopes, "redirectUris": client.redirect_uris, "enabled": client.enabled,
    }


def _audit(request, context, client, action):
    record_audit_event(
        action="identity.operator_oauth_client_" + action, organization=context.organization,
        actor=request.user, object_type="OperatorOAuthClient", object_id=str(client.public_id),
        request=request,
    )


def _client(context, client_id, *, locked=False):
    items = OperatorOAuthClient.objects.filter(public_id=client_id, organization_id=context.organization_id)
    client = (items.select_for_update() if locked else items).first()
    if client is None:
        raise Http404
    return client


@csrf_protect
@require_http_methods(["GET", "POST"])
def clients(request):
    context = _manager(request)
    if request.method == "GET":
        items = OperatorOAuthClient.objects.filter(organization_id=context.organization_id).order_by("label", "id")
        return _protect(JsonResponse({"items": [_payload(item) for item in items[:200]]}))
    try:
        fields = _profile(_data(request, {"label", "redirectUris", "scopes", "enabled"}))
    except ValidationError:
        return _error()
    secret = token_urlsafe(32)
    client = OperatorOAuthClient.objects.create(
        organization_id=context.organization_id, secret_hash=make_password(secret), **fields,
    )
    _audit(request, context, client, "register")
    return _protect(JsonResponse({"application": _payload(client), "secret": secret}, status=201))


@csrf_protect
@require_http_methods(["PATCH"])
def update_client(request, client_id):
    context = _manager(request)
    client = _client(context, client_id, locked=True)
    try:
        data = _data(request, {"label", "redirectUris", "scopes", "enabled", "revision"})
        fields = _profile(data)
    except ValidationError:
        return _error()
    if type(data["revision"]) is not int or data["revision"] != client.revision:
        return _error(409)
    changed = [key for key, value in fields.items() if getattr(client, key) != value]
    if client.provision_installation_id and (set(changed) - {"enabled"} or fields["enabled"] and not client.enabled):
        return _error(409)
    if changed:
        for key in changed:
            setattr(client, key, fields[key])
        client.revision += 1
        client.save(update_fields=[*changed, "revision"])
        _audit(request, context, client, "updated")
    return _protect(JsonResponse({"application": _payload(client)}))


@csrf_protect
@require_POST
def rotate(request, client_id):
    context = _manager(request)
    client = _client(context, client_id, locked=True)
    try:
        data = _data(request, {"revision"})
    except ValidationError:
        return _error()
    if type(data["revision"]) is not int or data["revision"] != client.revision:
        return _error(409)
    if client.provision_installation_id:
        return _error(409)
    secret = token_urlsafe(32)
    client.secret_hash = make_password(secret)
    client.revision += 1
    client.save(update_fields=["secret_hash", "revision"])
    _audit(request, context, client, "rotate")
    return _protect(JsonResponse({"application": _payload(client), "secret": secret}))


@require_http_methods(["GET"])
def grants(request, client_id):
    context = _manager(request)
    client = _client(context, client_id)
    items = []
    for grant in current_grants(context.organization_id, client=client)[:100]:
        user = grant.membership.user
        items.append({"id": grant.pk, "operator": user.full_name or user.email,
                      "authorizedAt": grant.authorized_at.isoformat() if grant.authorized_at else None,
                      "scopes": grant.scopes})
    return _protect(JsonResponse({"items": items}))


@csrf_protect
@require_POST
def revoke(request, client_id, grant_id):
    context = _manager(request)
    client = _client(context, client_id)
    updated = OperatorOAuthGrant.objects.filter(
        pk=grant_id, client=client, organization_id=context.organization_id, revoked=False,
    ).update(revoked=True)
    if not updated:
        raise Http404
    _audit(request, context, client, "grant_revoked")
    return _protect(JsonResponse({}))
