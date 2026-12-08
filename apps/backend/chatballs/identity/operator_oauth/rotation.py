"""Authenticated refresh generations; no per-rotation database rows for durable grants."""

import re
from math import floor

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

OPERATION = re.compile(r"[A-Za-z0-9_-]{43}")
_SIGNED = re.compile(r"cbopr_([0-9a-f]{16})([0-9a-f]{16})([0-9a-f]{32})")


def _mac(label, inputs):
    return salted_hmac("chatballs.operator-oauth." + label, inputs, algorithm="sha256").hexdigest()


def _context(client, family, generation):
    return f"{client.organization_id}:{client.pk}:{family}:{generation}"


def refresh_token(client, family, generation):
    mac = _mac("refresh.v2", _context(client, family, generation))[:32]
    return f"cbopr_{family:016x}{generation:016x}{mac}"


def authenticate_refresh(client, token):
    match = _SIGNED.fullmatch(token)
    if not match:
        return None
    family, generation = (int(value, 16) for value in match.groups()[:2])
    if not (0 < family < 2**63 and 0 <= generation < 2**63):
        return None
    if not constant_time_compare(token, refresh_token(client, family, generation)):
        return None
    return family, generation


def access_token(grant, generation, operation):
    return "cbop_" + _mac("access-recovery.v1", _context(grant.client, grant.pk, generation) + ":" + operation)[:48]


def recover(grant, operation):
    return {
        "token_type": "Bearer", "scope": " ".join(grant.scopes),
        "access_token": access_token(grant, grant.rotations, operation),
        "refresh_token": refresh_token(grant.client, grant.pk, grant.rotations),
        "expires_in": max(0, floor((grant.token_expires_at - timezone.now()).total_seconds())),
    }
