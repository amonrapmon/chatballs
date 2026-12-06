"""Small fixed contract shared by the browser and confidential machine endpoints."""

import base64
import binascii
import hashlib
import json
import re
from urllib.parse import urlsplit
from uuid import UUID

from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.http import Http404
from django.utils.crypto import constant_time_compare

from chatballs.identity.operator_oauth.models import TrustedPortalInstallation
from chatballs.identity.operator_oauth.policy import VERIFIER, allowed_callback, enabled

CALLBACK_PATH = "/api/chatballs/provision/callback"
COMPANY = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,49}")
HOST = re.compile(r"[a-z][a-z0-9-]{0,31}")
CODE = re.compile(r"[A-Za-z0-9_-]{43}")


def exact_callback(value):
    clean = allowed_callback(value)
    if urlsplit(clean).path != CALLBACK_PATH:
        raise ValidationError("Invalid trusted installation callback path")
    return clean


def validate_surface(request):
    if not enabled() or not request.is_secure() or request.GET:
        raise Http404


def data(request, fields):
    if request.content_type != "application/json" or len(request.body) > 4096:
        raise ValidationError("invalid request")
    try:
        values = json.loads(request.body)
    except (ValueError, UnicodeDecodeError) as error:
        raise ValidationError("invalid request") from error
    if not isinstance(values, dict) or set(values) != fields:
        raise ValidationError("invalid request")
    return values


def uuid(value):
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError) as error:
        raise ValidationError("invalid identifier") from error
    if str(parsed) != value:
        raise ValidationError("invalid identifier")
    return parsed


def install_lock(installation_id):
    """Machine endpoints and every administrator mutation use the same lock."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 481031))", [str(installation_id)])


def locked_trust(request):
    validate_surface(request)
    if request.COOKIES or request.headers.get("Origin"):
        raise ValidationError("invalid request")
    # Never trust X-Forwarded-For for a backchannel rate limit.
    peer = hashlib.sha256(str(request.META.get("REMOTE_ADDR", ""))[:64].encode()).hexdigest()
    key = f"operator-provision:{peer}"
    if not cache.add(key, 1, 60):
        try:
            if cache.incr(key) > 90:
                return None, 429
        except ValueError:
            return None, 429
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "basic" or not 1 <= len(value) <= 256:
        return None, 401
    try:
        identifier, secret = base64.b64decode(value, validate=True).decode("ascii").split(":", 1)
        installation_id = uuid(identifier)
    except (ValueError, UnicodeError, binascii.Error, ValidationError):
        return None, 401
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret):
        return None, 401
    # Wrong credentials do not lock another installation while hashing.
    trust = TrustedPortalInstallation.objects.filter(pk=installation_id, enabled=True).first()
    if not trust or not check_password(secret, trust.secret_hash):
        return None, 401
    install_lock(installation_id)
    current = TrustedPortalInstallation.objects.filter(pk=installation_id, enabled=True, revision=trust.revision).first()
    if not current:
        return None, 401
    return current, 200


def verifies(verifier, challenge):
    if not isinstance(verifier, str) or not VERIFIER.fullmatch(verifier):
        return False
    actual = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return constant_time_compare(actual, challenge)
