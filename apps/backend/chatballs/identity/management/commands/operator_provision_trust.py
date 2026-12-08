"""Manage installation-level machine trust without writing credentials to stdout."""

import os
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from chatballs.identity.operator_oauth.models import (
    OperatorProvisionRequest,
    TrustedPortalInstallation,
)
from chatballs.identity.operator_provision.security import exact_callback, install_lock


class Command(BaseCommand):
    help = "Manage Portal installation trust (installation administrator; migration role required)."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=("register", "rotate", "revoke", "list", "prune"))
        parser.add_argument("--installation-id", type=UUID)
        parser.add_argument("--name")
        parser.add_argument("--callback")
        parser.add_argument("--secret-file", type=Path)

    def handle(self, *args, **options):
        op = options["operation"]
        identifier = options["installation_id"]
        destination = options["secret_file"]
        if op == "list":
            for row in TrustedPortalInstallation.objects.order_by("label", "id"):
                self.stdout.write(f"{row.pk}\t{row.label}\t{row.callback}\t{'enabled' if row.enabled else 'revoked'}")
            return
        if op == "prune":
            removed, _ = OperatorProvisionRequest.objects.filter(expires_at__lte=timezone.now()).delete()
            self.stdout.write(f"Pruned {removed} expired provisioning receipts.")
            return
        if op in ("rotate", "revoke") and not identifier:
            raise CommandError("Provide --installation-id.")
        if op in ("register", "rotate") and not destination:
            raise CommandError("Provide --secret-file for delivery to a new mode-0600 file.")
        if op == "register":
            label = (options["name"] or "").strip()
            if not 1 <= len(label) <= 100 or any(ord(char) < 32 or ord(char) == 127 for char in label):
                raise CommandError("Provide a printable installation name.")
            try:
                callback = exact_callback(options["callback"] or "")
            except ValidationError as error:
                raise CommandError("Provide the exact HTTPS provisioning callback.") from error
        written = False
        secret = token_urlsafe(32) if op != "revoke" else None
        try:
            with transaction.atomic():
                if op == "register":
                    row = TrustedPortalInstallation.objects.create(
                        label=label, callback=callback, secret_hash=make_password(secret),
                    )
                else:
                    install_lock(identifier)
                    row = TrustedPortalInstallation.objects.filter(pk=identifier, enabled=True).first()
                    if not row:
                        raise CommandError("Unknown or already-revoked installation.")
                    row.revision += 1
                    if op == "rotate":
                        row.secret_hash = make_password(secret)
                        row.save(update_fields=["revision", "secret_hash"])
                    else:
                        row.enabled = False
                        row.save(update_fields=["revision", "enabled"])
                    OperatorProvisionRequest.objects.filter(installation=row).delete()
                if secret:
                    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    written = True
                    with os.fdopen(fd, "w") as stream:
                        stream.write(secret + "\n")
        except (IntegrityError, OSError) as error:
            if written:
                destination.unlink(missing_ok=True)
            raise CommandError("The callback is already registered, or the secret file is not writable.") from error
        except BaseException:
            if written:
                destination.unlink(missing_ok=True)
            raise
        self.stdout.write(f"Installation ID: {row.pk}")
