"""Tenant-owned client configuration and single-use OAuth code receipts."""

import uuid

from django.db import models


class TrustedPortalInstallation(models.Model):
    """Global machine trust. Only the installation administrator may mutate it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    label = models.CharField(max_length=100)
    callback = models.CharField(max_length=512, unique=True)
    secret_hash = models.CharField(max_length=128)
    revision = models.PositiveIntegerField(default=1)
    enabled = models.BooleanField(default=True)

    def __str__(self):
        return str(self.pk)


class OperatorProvisionRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    installation = models.ForeignKey(TrustedPortalInstallation, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    expires_at = models.DateTimeField(db_index=True)
    company_id = models.CharField(max_length=50)
    operator_callback = models.CharField(max_length=512)
    state = models.CharField(max_length=128)
    pkce_challenge = models.CharField(max_length=43)
    scopes = models.JSONField()
    phase = models.CharField(max_length=12, default="browser")
    organization_id = models.BigIntegerField(null=True)
    membership_id = models.BigIntegerField(null=True)
    authorize_session = models.TextField(default="")
    code_digest = models.CharField(max_length=64, unique=True, null=True)
    reserved_client_id = models.UUIDField(null=True)
    reserved_secret = models.TextField(default="")

    def __str__(self):
        return str(self.pk)


class OperatorOAuthClient(models.Model):
    organization = models.ForeignKey("identity.Organization", on_delete=models.CASCADE)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    label = models.CharField(max_length=100)
    secret_hash = models.CharField(max_length=128)
    redirect_uris = models.JSONField(default=list)
    scopes = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=1)
    enabled = models.BooleanField(default=True)
    provision_installation = models.ForeignKey(TrustedPortalInstallation, null=True, on_delete=models.PROTECT)
    provision_company = models.CharField(max_length=50, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provision_installation", "provision_company"],
                                    name="operator_provision_unique_company"),
        ]

    def __str__(self):
        return str(self.public_id)


class OperatorOAuthGrant(models.Model):
    organization = models.ForeignKey("identity.Organization", on_delete=models.CASCADE)
    client = models.ForeignKey(OperatorOAuthClient, on_delete=models.CASCADE)
    membership = models.ForeignKey("identity.OrganizationMembership", on_delete=models.CASCADE)
    client_revision = models.PositiveIntegerField()
    session_reference = models.TextField()
    security_stamp = models.CharField(max_length=64, blank=True, default="")
    refresh_operation = models.CharField(max_length=64, blank=True, default="")
    refresh_recovery_until = models.DateTimeField(null=True)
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
    rotations = models.PositiveBigIntegerField(default=0)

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
