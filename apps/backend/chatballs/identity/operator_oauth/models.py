"""Tenant-owned client configuration and single-use OAuth code receipts."""

import uuid

from django.db import models


class OperatorOAuthClient(models.Model):
    organization = models.ForeignKey("identity.Organization", on_delete=models.CASCADE)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    label = models.CharField(max_length=100)
    secret_hash = models.CharField(max_length=128)
    redirect_uris = models.JSONField(default=list)
    scopes = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=1)
    enabled = models.BooleanField(default=True)

    def __str__(self):
        return str(self.public_id)


class OperatorOAuthGrant(models.Model):
    organization = models.ForeignKey("identity.Organization", on_delete=models.CASCADE)
    client = models.ForeignKey(OperatorOAuthClient, on_delete=models.CASCADE)
    membership = models.ForeignKey("identity.OrganizationMembership", on_delete=models.CASCADE)
    client_revision = models.PositiveIntegerField()
    session_reference = models.TextField()
    consent_nonce = models.UUIDField(unique=True, editable=False)
    code_digest = models.CharField(max_length=64, unique=True, editable=False)
    code_expires_at = models.DateTimeField(db_index=True)
    pkce_challenge = models.CharField(max_length=43)
    redirect_uri = models.CharField(max_length=512)
    scopes = models.JSONField()
    token_digest = models.CharField(max_length=64, null=True, unique=True, editable=False)
    token_expires_at = models.DateTimeField(null=True, db_index=True)
    revoked = models.BooleanField(default=False)
    authorized_at = models.DateTimeField(null=True)
    authorization_expires_at = models.DateTimeField(null=True, db_index=True)
    idle_expires_at = models.DateTimeField(null=True, db_index=True)
    rotations = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return str(self.pk)


class OperatorOAuthRefresh(models.Model):
    organization = models.ForeignKey("identity.Organization", on_delete=models.CASCADE)
    grant = models.ForeignKey(OperatorOAuthGrant, on_delete=models.CASCADE, related_name="refresh_receipts")
    digest = models.CharField(max_length=64, unique=True, editable=False)
    used_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["grant"], condition=models.Q(used_at__isnull=True),
                                    name="operator_oauth_one_current_refresh"),
        ]

    def __str__(self):
        return str(self.pk)
