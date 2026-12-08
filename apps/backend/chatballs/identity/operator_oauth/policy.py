"""OAuth scopes are an allowlist, not a second role policy."""

import re
from datetime import timedelta
from time import time
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from chatballs.identity.crypto import decrypt_secret
from chatballs.identity.policy import has_capability_any_scope

LOGIN_AUTH_KEY = "identity_operator_login"
CONTEXT_AGE = 600
CODE_TTL = 60
ACCESS_TTL = 300
AUTHORIZATION_TTL = 12 * 60 * 60
REFRESH_IDLE_TTL = 30 * 60
MAX_ROTATIONS = 256  # legacy session-bound grants only


def durable_deadlines(now, authorized_at):
    idle = now + timedelta(seconds=settings.CHATBALLS_OPERATOR_OAUTH_IDLE_SECONDS)
    maximum = settings.CHATBALLS_OPERATOR_OAUTH_ABSOLUTE_SECONDS
    absolute = authorized_at + timedelta(seconds=maximum) if maximum else None
    return (min(idle, absolute) if absolute else idle), absolute
READ = "conversations:read"
SEND = "messages:send"
REALTIME = "conversations:realtime"
CONTACT_REFERENCE = "contacts:reference"
SUPPORTED_SCOPES = {READ: "conversations.view", SEND: "conversations.operate",
                    REALTIME: "conversations.view", CONTACT_REFERENCE: "conversations.view"}
ROUTE_SCOPES = {
    ("conversation-list", "GET"): READ,
    ("conversation-client-avatar", "GET"): READ,
    ("conversation-contact-reference", "GET"): CONTACT_REFERENCE,
    ("conversation-messages", "GET"): READ,
    ("conversation-messages", "POST"): SEND,
}
TOKEN = re.compile(r"cbop_[a-zA-Z0-9]{48}")
REFRESH_TOKEN = re.compile(r"cbopr_[a-zA-Z0-9]{64}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
STATE = re.compile(r"[A-Za-z0-9._~-]{32,128}")


def enabled():
    return getattr(settings, "CHATBALLS_OPERATOR_OAUTH", False) and (
        getattr(settings, "CHATBALLS_RUNTIME_SURFACE", None) == "app"
    )


def allowed_callback(value: str) -> str:
    if not value.isascii() or not 1 <= len(value) <= 512 or re.search(r"[\s\\#?%\x00-\x1f\x7f]", value):
        raise ValidationError("Use an exact HTTPS callback path without query, fragment or escapes.")
    try:
        parts = urlsplit(value)
        valid = parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
        valid = valid and bool(re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", parts.hostname))
        valid = valid and parts.netloc in {parts.hostname, f"{parts.hostname}:{parts.port}"}
        valid = valid and parts.path.startswith("/") and not parts.path.startswith("//")
        valid = valid and not {".", ".."}.intersection(parts.path.split("/"))
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError("Use an exact HTTPS callback path without embedded credentials.")
    return value


def mark_native_login(request, *, totp: bool):
    if not enabled():
        return
    user = request.user
    request.session[LOGIN_AUTH_KEY] = {
        "at": int(time()),
        "totp": _totp_fingerprint(user) if totp else "",
    }


def _totp_fingerprint(user):
    return salted_hmac("chatballs.operator-oauth.totp", user.totp_secret or "", algorithm="sha256").hexdigest()


def session_fingerprint(session_key):
    return salted_hmac("chatballs.operator-oauth.session", session_key, algorithm="sha256").hexdigest()


def valid_membership(membership, scopes):
    user = membership.user
    return (
        user.is_active
        and not user.must_change_password
        and membership.blocked_at is None
        and membership.dismissed_at is None
        and (not membership.totp_required or user.totp_enabled)
        and bool(scopes)
        and (REALTIME not in scopes or READ in scopes)
        and all(scope in SUPPORTED_SCOPES and has_capability_any_scope(membership, SUPPORTED_SCOPES[scope])
                for scope in scopes)
    )


def _native_identity_matches(user, data):
    from chatballs.identity.auth.totp_utils import TOTP_SESSION_KEY

    return (
        user.is_active
        and not user.must_change_password
        and str(data.get(SESSION_KEY)) == str(user.pk)
        and data.get(BACKEND_SESSION_KEY) in settings.AUTHENTICATION_BACKENDS
        and constant_time_compare(str(data.get(HASH_SESSION_KEY, "")), user.get_session_auth_hash())
        and TOTP_SESSION_KEY not in data
    )


def valid_login_data(membership, data, *, fresh=False):
    """Explicit native login proof for management and trusted provisioning."""
    user = membership.user
    proof = data.get(LOGIN_AUTH_KEY)
    if not isinstance(proof, dict) or type(proof.get("at")) is not int:
        return False
    age = time() - proof["at"]
    if age < 0 or (fresh and age > CONTEXT_AGE):
        return False
    needs_otp = user.totp_enabled or membership.totp_required
    checked_otp = str(proof.get("totp", ""))
    correct_method = (bool(user.totp_secret) and constant_time_compare(checked_otp, _totp_fingerprint(user))
                      if needs_otp else not checked_otp)
    return correct_method and _native_identity_matches(user, data)


def valid_personal_session(membership, data):
    """Personal consent and legacy grants use a live native session, not a recent login.

    Before Operator OAuth was enabled, native sessions did not record its login
    proof. An authenticated password-only session does not need that marker.
    A TOTP-enabled/required account still needs proof for the current secret
    from this session; an account-level timestamp cannot prove it.
    """
    if LOGIN_AUTH_KEY in data:
        return valid_login_data(membership, data)
    user = membership.user
    return not (user.totp_enabled or membership.totp_required) and _native_identity_matches(user, data)


def trusted_client(client):
    if not client.provision_installation_id:
        return True
    from chatballs.identity.operator_oauth.models import TrustedPortalInstallation

    return TrustedPortalInstallation.objects.filter(pk=client.provision_installation_id, enabled=True).exists()


def security_stamp(membership):
    """Fingerprint current security credentials without retaining their values."""
    user = membership.user
    parts = (str(membership.pk), str(user.pk), user.get_session_auth_hash(),
             _totp_fingerprint(user), str(user.totp_enabled), str(membership.totp_required),
             str(user.operator_oauth_epoch), str(membership.operator_oauth_epoch))
    return salted_hmac("chatballs.operator-oauth.security.v1", "|".join(parts), algorithm="sha256").hexdigest()


def live_session_expiry(grant, *, now=None):
    """Return the usable deadline; only unexchanged/legacy grants need a browser."""
    now = now or timezone.now()
    client = grant.client
    member = grant.membership
    if not (
        not grant.revoked
        and client.enabled
        and trusted_client(client)
        and grant.organization_id == client.organization_id == member.organization_id
        and grant.client_revision == client.revision
        and grant.redirect_uri in client.redirect_uris
        and set(grant.scopes).issubset(client.scopes)
        and valid_membership(member, grant.scopes)
        and (grant.authorization_expires_at is None or grant.authorization_expires_at > now)
        and (grant.idle_expires_at is None or grant.idle_expires_at > now)
    ):
        return None
    if grant.security_stamp:
        if not constant_time_compare(grant.security_stamp, security_stamp(member)):
            return None
        if grant.authorized_at is not None:
            return grant.idle_expires_at
    if not grant.session_reference:
        return None
    key = decrypt_secret(grant.session_reference)
    session = Session.objects.filter(session_key=key, expire_date__gt=now).first() if key else None
    return session.expire_date if session and valid_personal_session(member, session.get_decoded()) else None


def grant_valid(grant):
    return live_session_expiry(grant) is not None
