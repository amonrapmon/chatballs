"""OAuthLib protocol engine, with application-owned authorization and storage."""

import base64
import binascii
import hashlib
from datetime import timedelta
from uuid import UUID

from django.contrib.auth.hashers import check_password
from django.db.models import Q
from django.utils import timezone
from oauthlib.common import generate_token
from oauthlib.oauth2 import RequestValidator, WebApplicationServer
from oauthlib.oauth2.rfc6749 import errors

from chatballs.identity.audit import record_audit_event
from chatballs.identity.crypto import encrypt_secret
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import (
    ACCESS_TTL,
    CHALLENGE,
    CODE_TTL,
    STATE,
    grant_valid,
)


def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def client_for(organization_id, client_id):
    try:
        public_id = UUID(client_id)
    except (AttributeError, TypeError, ValueError):
        return None
    if str(public_id) != client_id:
        return None
    return OperatorOAuthClient.objects.filter(
        public_id=public_id, organization_id=organization_id, enabled=True,
    ).first()


class OperatorValidator(RequestValidator):
    def __init__(self, organization_id, *, consent=None):
        self.organization_id = organization_id
        self.consent = consent
        self.receipt = None

    def validate_client_id(self, client_id, request):
        request.client = client_for(self.organization_id, client_id)
        return request.client is not None

    def validate_redirect_uri(self, client_id, redirect_uri, request):
        return redirect_uri in request.client.redirect_uris

    def get_default_redirect_uri(self, client_id, request):
        return None

    def validate_response_type(self, client_id, response_type, client, request):
        return response_type == "code"

    def get_default_scopes(self, client_id, request):
        return []

    def validate_scopes(self, client_id, scopes, client, request):
        return bool(scopes) and set(scopes).issubset(client.scopes)

    def is_pkce_required(self, client_id, request):
        return True

    def save_authorization_code(self, client_id, code, request):
        member, browser_session, nonce = self.consent
        OperatorOAuthGrant.objects.create(
            organization_id=self.organization_id,
            client=request.client,
            membership=member,
            client_revision=request.client.revision,
            session_reference=encrypt_secret(browser_session),
            consent_nonce=nonce,
            code_digest=digest(code["code"]),
            code_expires_at=timezone.now() + timedelta(seconds=CODE_TTL),
            pkce_challenge=request.code_challenge,
            redirect_uri=request.redirect_uri,
            scopes=request.scopes,
        )

    def client_authentication_required(self, request):
        return True

    def authenticate_client(self, request):
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic" or not 1 <= len(value) <= 256:
            return False
        try:
            identifier, secret = base64.b64decode(value, validate=True).decode("ascii").split(":", 1)
        except (ValueError, UnicodeError, binascii.Error):
            return False
        client = client_for(self.organization_id, identifier)
        if client is None or not 32 <= len(secret) <= 100 or not check_password(secret, client.secret_hash):
            return False
        # OAuthLib expects this client attribute, while the domain model uses public_id.
        client.client_id = identifier
        request.client = client
        return True

    def validate_grant_type(self, client_id, grant_type, client, request):
        return grant_type == "authorization_code"

    def validate_code(self, client_id, code, client, request):
        receipt = (OperatorOAuthGrant.objects.select_for_update(of=("self",))
                   .select_related("client", "membership__user").filter(
                       organization_id=self.organization_id, client_id=client.pk, code_digest=digest(code),
                   ).filter(Q(code_expires_at__gt=timezone.now()) |
                            Q(token_expires_at__gt=timezone.now())).first())
        if receipt is None or not grant_valid(receipt):
            return False
        self.receipt = receipt
        request.user = receipt.membership.user
        request.scopes = receipt.scopes
        return True

    def get_code_challenge(self, code, request):
        return self.receipt.pkce_challenge

    def get_code_challenge_method(self, code, request):
        return "S256"

    def confirm_redirect_uri(self, client_id, code, redirect_uri, client, request):
        return not request.using_default_redirect_uri and self.receipt.redirect_uri == redirect_uri

    def save_bearer_token(self, token, request):
        receipt = self.receipt
        receipt.token_digest = digest(token["access_token"])
        receipt.token_expires_at = timezone.now() + timedelta(seconds=ACCESS_TTL)
        receipt.save(update_fields=["token_digest", "token_expires_at"])
        record_audit_event(
            action="identity.operator_oauth_token_issued", actor=request.user,
            organization=receipt.organization, object_type="OperatorOAuthClient",
            object_id=str(receipt.client.public_id), payload={"scopes": receipt.scopes},
        )

    def invalidate_authorization_code(self, client_id, code, request):
        # The token digest marks it consumed. Keep the receipt just long enough to
        # detect authenticated PKCE-bound replay and revoke its existing token.
        pass

    def after_token_validation(self, request):
        if self.receipt.token_digest:
            self.receipt.revoked = True
            self.receipt.save(update_fields=["revoked"])
            record_audit_event(
                action="identity.operator_oauth_code_reused", actor=request.user,
                organization=self.receipt.organization, object_type="OperatorOAuthClient",
                object_id=str(self.receipt.client.public_id),
            )
            raise errors.InvalidGrantError(request=request)


def create_server(validator):
    server = WebApplicationServer(
        validator, token_expires_in=ACCESS_TTL,
        token_generator=lambda request: "cbop_" + generate_token(48),
    )
    server.auth_grant.refresh_token = False
    server.auth_grant.custom_validators.pre_auth.append(_strict_authorization)
    server.auth_grant.custom_validators.post_token.append(validator.after_token_validation)
    return server


def _strict_authorization(request):
    if (request.response_mode not in (None, "query") or request.code_challenge_method != "S256"
            or not CHALLENGE.fullmatch(request.code_challenge or "") or not STATE.fullmatch(request.state or "")):
        raise errors.InvalidRequestError()
    return {}
