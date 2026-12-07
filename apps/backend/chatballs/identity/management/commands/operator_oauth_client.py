"""Provision a confidential operator application as the installation maintainer."""

import os
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from chatballs.identity.audit import record_audit_event
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import SUPPORTED_SCOPES, allowed_callback
from chatballs.tenancy.database import tenant_atomic
from chatballs.tenancy.lookup import organization_by_public_id


class Command(BaseCommand):
    help = "Register, rotate or disable a trusted Operator OAuth client. Requires the migration role."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=("register", "rotate", "disable", "prune"))
        parser.add_argument("organization", type=UUID)
        parser.add_argument("--client-id", type=UUID)
        parser.add_argument("--name")
        parser.add_argument("--redirect", action="append", default=[])
        parser.add_argument("--scope", action="append", choices=sorted(SUPPORTED_SCOPES), default=[])
        parser.add_argument("--secret-file", type=Path)

    def handle(self, *args, **options):
        operation = options["operation"]
        destination = options["secret_file"]
        client_id = options["client_id"]
        organization = organization_by_public_id(options["organization"])
        if organization is None:
            raise CommandError("Unknown organization.")
        if operation in {"register", "rotate"} and not destination:
            raise CommandError("Provide --secret-file for delivery to a new mode-0600 file.")
        if operation in {"rotate", "disable"} and not client_id:
            raise CommandError("Provide --client-id.")
        if operation == "register":
            if not (options["name"] and 1 <= len(options["name"].strip()) <= 100
                    and options["scope"] and 1 <= len(options["redirect"]) <= 10):
                raise CommandError("Provide a name, allowed scopes and one to ten exact HTTPS redirect URIs.")
            try:
                redirects = sorted({allowed_callback(value) for value in options["redirect"]})
            except ValidationError as error:
                raise CommandError(error.messages[0]) from error

        if operation == "prune":
            with tenant_atomic(organization.pk):
                now = timezone.now()
                count, _ = OperatorOAuthGrant.objects.filter(organization=organization).filter(
                    Q(token_expires_at__isnull=True, code_expires_at__lte=now)
                    | Q(authorization_expires_at__isnull=True, token_expires_at__lte=now, security_stamp="")
                    | Q(authorization_expires_at__lte=now) | Q(idle_expires_at__lte=now) | Q(revoked=True),
                ).delete()
            self.stdout.write(f"Pruned {count} expired credential receipts.")
            return

        issued_file = False
        try:
            secret = token_urlsafe(32) if operation in {"register", "rotate"} else ""
            with tenant_atomic(organization.pk), transaction.atomic():
                if operation == "register":
                    client = OperatorOAuthClient.objects.create(
                        organization=organization, label=options["name"].strip(), secret_hash=make_password(secret),
                        redirect_uris=redirects, scopes=sorted(set(options["scope"])),
                    )
                else:
                    client = OperatorOAuthClient.objects.select_for_update().filter(
                        organization=organization, public_id=client_id,
                    ).first()
                    if client is None:
                        raise CommandError("Unknown client.")
                    client.revision += 1
                    if operation == "rotate":
                        client.secret_hash = make_password(secret)
                        client.save(update_fields=["revision", "secret_hash"])
                    else:
                        client.enabled = False
                        client.save(update_fields=["revision", "enabled"])
                if secret:
                    with os.fdopen(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
                        issued_file = True
                        stream.write(secret + "\n")
                record_audit_event(
                    action="identity.operator_oauth_client_" + operation, organization=organization,
                    object_type="OperatorOAuthClient", object_id=str(client.public_id),
                )
        except BaseException:
            if issued_file:
                destination.unlink(missing_ok=True)
            raise
        self.stdout.write(f"Client ID: {client.public_id}")
