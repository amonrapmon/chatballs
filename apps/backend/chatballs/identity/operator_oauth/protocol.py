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
from chatballs.identity.operator_oauth.models import (
    OperatorOAuthClient,
    OperatorOAuthGrant,
    OperatorOAuthRefresh,
)
from chatballs.identity.operator_oauth.policy import (
    ACCESS_TTL,
    AUTHORIZATION_TTL,
    CHALLENGE,
    CODE_TTL,
    MAX_ROTATIONS,
    REFRESH_IDLE_TTL,
    STATE,
    durable_deadlines,
    live_session_expiry,
    security_stamp,
    trusted_client,
)
from chatballs.identity.operator_oauth.rotation import (
    access_token,
    authenticate_refresh,
    recover,
    refresh_token,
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
    client = OperatorOAuthClient.objects.filter(
        public_id=public_id, organization_id=organization_id, enabled=True,
    ).first()
    return client if client and trusted_client(client) else None


class OperatorValidator(RequestValidator):
    def __init__(self, organization_id, *, consent=None, operation=None):
        self.organization_id = organization_id
        self.consent = consent
        self.operation = operation
        self.recovered = None
        self.grant_failure = None
        self.refreshing = False
        self.receipt = None
        self.refresh_receipt = None
        self.source_expiry = None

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
            security_stamp=security_stamp(member),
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
        return grant_type in {"authorization_code", "refresh_token"}

    def validate_code(self, client_id, code, client, request):
        now = timezone.now()
        receipt = (OperatorOAuthGrant.objects.select_for_update(of=("self",))
                   .select_related("client", "membership__user").filter(
                       organization_id=self.organization_id, client_id=client.pk, code_digest=digest(code),
                   ).filter(Q(code_expires_at__gt=now) | Q(token_expires_at__gt=now)
                            | Q(authorization_expires_at__gt=now, idle_expires_at__gt=now)
                            | (Q(idle_expires_at__gt=now) & ~Q(security_stamp=""))).first())
        if receipt is None:
            return False
        self.source_expiry = live_session_expiry(receipt)
        if self.source_expiry is None:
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

    def _revoke_replay(self, action):
        receipt = self.receipt
        receipt.revoked = True
        receipt.save(update_fields=["revoked"])
        record_audit_event(
            action=action, actor=receipt.membership.user, organization=receipt.organization,
            object_type="OperatorOAuthClient", object_id=str(receipt.client.public_id),
        )

    def locked_family(self, client, family):
        return (OperatorOAuthGrant.objects.select_for_update(of=("self",))
                .select_related("client", "membership__user")
                .filter(pk=family, client_id=client.pk, organization_id=self.organization_id).first())

    def validate_refresh_token(self, token, client, request):
        signed = authenticate_refresh(client, token)
        if signed is not None:
            family, generation = signed
        else:
            family = (OperatorOAuthRefresh.objects.filter(
                organization_id=self.organization_id, digest=digest(token), grant__client_id=client.pk,
            ).values_list("grant_id", flat=True).first())
            if family is None:
                return False
            generation = None
        receipt = self.locked_family(client, family)
        if receipt is None or receipt.authorized_at is None:
            return False
        self.receipt = receipt
        now = timezone.now()
        self.source_expiry = live_session_expiry(receipt, now=now)
        if self.source_expiry is None:
            if generation is not None and generation <= receipt.rotations and (
                receipt.revoked or (receipt.idle_expires_at and receipt.idle_expires_at > now
                                   and (not receipt.authorization_expires_at or receipt.authorization_expires_at > now))
            ):
                self.grant_failure = "revoked"
            return False
        if generation is not None:
            if not receipt.security_stamp or generation > receipt.rotations:
                return False
            if generation < receipt.rotations:
                if (self.operation and generation + 1 == receipt.rotations
                        and receipt.refresh_operation == digest(self.operation)
                        and receipt.refresh_recovery_until and receipt.refresh_recovery_until > timezone.now()):
                    self.recovered = recover(receipt, self.operation)
                else:
                    self._revoke_replay("identity.operator_oauth_refresh_reused")
                # The view returns a recovered result only after full confidential authentication.
                return False
        else:
            refresh = OperatorOAuthRefresh.objects.filter(
                organization_id=self.organization_id, digest=digest(token), grant_id=receipt.pk,
            ).first()
            if refresh is None or self.operation:
                return False
            if refresh.used_at is not None:
                self._revoke_replay("identity.operator_oauth_refresh_reused")
                return False
            if receipt.rotations >= MAX_ROTATIONS:
                return False
            self.refresh_receipt = refresh
        self.refreshing = True
        request.user = receipt.membership.user
        request.scopes = receipt.scopes
        return True

    def grant_access_token(self, request):
        if self.receipt.security_stamp and self.refreshing and self.operation:
            return access_token(self.receipt, self.receipt.rotations + 1, self.operation)
        return "cbop_" + generate_token(48)

    def grant_refresh_token(self, request):
        if self.receipt.security_stamp:
            return refresh_token(self.receipt.client, self.receipt.pk, self.receipt.rotations + int(self.refreshing))
        return "cbopr_" + generate_token(64)

    def get_original_scopes(self, refresh_token, request):
        return self.receipt.scopes

    def rotate_refresh_token(self, request):
        return True

    def access_lifetime(self, request):
        now = timezone.now()
        if self.receipt.security_stamp:
            idle, _ = durable_deadlines(now, self.receipt.authorized_at or now)
            return max(0, int(min(ACCESS_TTL, (idle - now).total_seconds())))
        ends = [now + timedelta(seconds=ACCESS_TTL), self.source_expiry]
        if self.receipt.authorization_expires_at is not None:
            ends.append(self.receipt.authorization_expires_at)
        return max(0, int((min(ends) - now).total_seconds()))

    def save_bearer_token(self, token, request):
        receipt = self.receipt
        now = timezone.now()
        if not self.refreshing:
            receipt.authorized_at = now
            if receipt.security_stamp:
                receipt.session_reference = ""
            else:
                receipt.authorization_expires_at = min(self.source_expiry, now + timedelta(seconds=AUTHORIZATION_TTL))
        else:
            if self.refresh_receipt is not None:
                self.refresh_receipt.used_at = now
                self.refresh_receipt.save(update_fields=["used_at"])
            receipt.rotations += 1
        if receipt.security_stamp:
            receipt.idle_expires_at, receipt.authorization_expires_at = durable_deadlines(now, receipt.authorized_at)
            receipt.token_expires_at = min(receipt.idle_expires_at, now + timedelta(seconds=token["expires_in"]))
            receipt.refresh_operation = digest(self.operation) if self.refreshing and self.operation else ""
            receipt.refresh_recovery_until = (
                min(receipt.idle_expires_at, now + timedelta(days=7)) if receipt.refresh_operation else None
            )
        else:
            receipt.idle_expires_at = min(self.source_expiry, receipt.authorization_expires_at,
                                          now + timedelta(seconds=REFRESH_IDLE_TTL))
            receipt.token_expires_at = min(self.source_expiry, receipt.authorization_expires_at,
                                           now + timedelta(seconds=token["expires_in"]))
        receipt.token_digest = digest(token["access_token"])
        receipt.save(update_fields=[
            "authorized_at", "authorization_expires_at", "idle_expires_at", "rotations",
            "token_digest", "token_expires_at", "session_reference", "refresh_operation", "refresh_recovery_until",
        ])
        if not receipt.security_stamp:
            OperatorOAuthRefresh.objects.create(
                organization_id=self.organization_id, grant=receipt, digest=digest(token["refresh_token"]),
            )
        if not self.refreshing:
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
            self._revoke_replay("identity.operator_oauth_code_reused")
            raise errors.InvalidGrantError(request=request)


def create_server(validator):
    server = WebApplicationServer(
        validator, token_expires_in=validator.access_lifetime,
        token_generator=validator.grant_access_token,
        refresh_token_generator=validator.grant_refresh_token,
    )
    server.auth_grant.refresh_token = True
    server.auth_grant.custom_validators.pre_auth.append(_strict_authorization)
    server.auth_grant.custom_validators.post_token.append(validator.after_token_validation)
    return server


def _strict_authorization(request):
    if (request.response_mode not in (None, "query") or request.code_challenge_method != "S256"
            or not CHALLENGE.fullmatch(request.code_challenge or "") or not STATE.fullmatch(request.state or "")):
        raise errors.InvalidRequestError()
    return {}
