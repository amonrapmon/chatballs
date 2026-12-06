"""Cross-layer contract conformance for synthetic Chatballs and Portal actors."""

import base64
import hashlib
from io import StringIO
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.urls import reverse

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.identity.models import OrganizationMembership
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, TrustedPortalInstallation
from chatballs.identity.operator_oauth.policy import CONTEXT_AGE, LOGIN_AUTH_KEY
from chatballs.identity.operator_oauth.test_flow import OperatorOAuthFlowMixin

FIXED = "https://portal.example.net/api/chatballs/provision/callback"
OPERATOR_CALLBACK = "https://portal.example.net/api/chats/dkd-1/oauth/callback/chat-a"


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class ProvisionTests(OperatorOAuthFlowMixin, DomainEventTestBase):
    def setUp(self):
        super().setUp()
        self.machine_secret = token_urlsafe(32)
        self.trust = TrustedPortalInstallation.objects.create(
            label="Synthetic Portal", callback=FIXED, secret_hash=make_password(self.machine_secret),
        )
        self.verifier = token_urlsafe(32)
        self.state = token_urlsafe(32)

    @property
    def basic(self):
        return "Basic " + base64.b64encode(f"{self.trust.pk}:{self.machine_secret}".encode()).decode()

    def post_machine(self, name, data, **extra):
        return self.partner.post(reverse("operator-provision-" + name), data, secure=True,
                                 content_type="application/json", HTTP_AUTHORIZATION=self.basic, **extra)

    def start(self, **changes):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        return self.post_machine("start", {"company_id": "dkd-1", "host_key": "chat-a", "state": self.state,
                                           "code_challenge": challenge, "scopes": ["conversations:read"], **changes})

    def consent(self, request_id, organization=None):
        path = reverse("operator-provision-authorize", args=[request_id])
        preview = self.browser.get(path, secure=True)
        self.assertEqual(preview.status_code, 200, preview.content)
        payload = preview.json()
        self.assertEqual(payload["organizations"], [
            {"id": str(self.organization.public_id), "name": self.organization.name},
        ])
        return self.browser.post(path, {
            "decision": "allow", "consent": payload["consent"],
            "organization_id": str((organization or self.organization).public_id),
        }, secure=True, content_type="application/json",
            HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")

    def code_data(self, request_id):
        response = self.consent(request_id)
        self.assertEqual(response.status_code, 200, response.content)
        callback = urlsplit(response.json()["callback"])
        self.assertEqual(f"{callback.scheme}://{callback.netloc}{callback.path}", FIXED)
        fields = parse_qs(callback.query)
        self.assertEqual(fields["state"], [self.state])
        return {"code": fields["code"][0], "code_verifier": self.verifier}

    def test_runtime_atomic_promote_idempotent_and_forged_org_denied(self):
        self.native_login()
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE chatballs_runtime_app")
        try:
            self.assertEqual(self.start(company_id="../other").status_code, 400)
            start = self.start()
            self.assertEqual(start.status_code, 201, start.content)
            rid = start.json()["request_id"]
            self.assertEqual(self.consent(rid, self.foreign).status_code, 403)
            code = self.code_data(rid)
            self.assertEqual(self.post_machine("redeem", {**code, "code_verifier": token_urlsafe(32)}).status_code, 400)
            receipt = self.post_machine("redeem", code)
            self.assertEqual(receipt.status_code, 200, receipt.content)
            issued = receipt.json()
            self.assertEqual(issued["redirect_uri"], OPERATOR_CALLBACK)
            self.assertEqual(self.post_machine("redeem", code).json(), issued)
            self.assertEqual(OperatorOAuthClient.objects.count(), 0)  # forced tenant RLS
            fields = {"request_id": rid, "code_verifier": self.verifier}
            for _ in range(2):
                result = self.post_machine("activate", fields)
                self.assertEqual(result.status_code, 200, result.content)
                self.assertEqual(result.json(), {"request_id": rid, "active": True})
            self.assertEqual(self.post_machine("redeem", code).status_code, 400)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("RESET ROLE")
        client = OperatorOAuthClient.objects.get(public_id=issued["client_id"])
        self.assertEqual(client.organization_id, self.organization.pk)
        self.assertEqual(client.provision_installation_id, self.trust.pk)
        self.assertEqual(OperatorOAuthClient.objects.filter(provision_installation=self.trust).count(), 1)
        cfg = reverse("operator-oauth-configuration", args=[self.organization.public_id])
        credential = "Basic " + base64.b64encode(
            f"{client.public_id}:{issued['client_secret']}".encode()).decode()
        self.assertEqual(self.partner.get(cfg, secure=True, HTTP_AUTHORIZATION=credential).status_code, 200)
        call_command("operator_provision_trust", "revoke", installation_id=self.trust.pk, stdout=StringIO())
        self.assertEqual(self.partner.get(cfg, secure=True, HTTP_AUTHORIZATION=credential).status_code, 401)
        self.assertEqual(self.start().status_code, 401)

    def test_personal_consent_does_not_relax_administrative_freshness(self):
        self.native_login()
        rid = self.start().json()["request_id"]
        url = reverse("operator-provision-authorize", args=[rid])
        preview = self.browser.get(url, secure=True)
        self.assertEqual(preview.status_code, 200)
        session = preview.wsgi_request.session
        proof = session[LOGIN_AUTH_KEY]
        session[LOGIN_AUTH_KEY] = {**proof, "at": proof["at"] - CONTEXT_AGE - 1}
        session.save()
        self.assertEqual(self.form().status_code, 200)
        self.assertEqual(self.browser.get(url, secure=True).json(), {"error": "authentication_required"})
        response = self.browser.post(url, {
            "decision": "allow", "consent": preview.json()["consent"],
            "organization_id": str(self.organization.public_id),
        }, secure=True, content_type="application/json",
            HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 403)

    def test_admin_role_is_rechecked_before_activation(self):
        self.native_login()
        rid = self.start().json()["request_id"]
        code = self.code_data(rid)
        self.assertEqual(self.post_machine("redeem", code).status_code, 200)
        OrganizationMembership.objects.filter(pk=self.member.pk).update(role="EMPLOYEE")
        self.assertEqual(self.post_machine("activate", {"request_id": rid, "code_verifier": self.verifier}).status_code, 403)
        self.assertFalse(OperatorOAuthClient.objects.filter(provision_installation=self.trust).exists())

    def test_rotation_invalidates_pending_but_not_existing_manual_app(self):
        self.native_login()
        rid = self.start().json()["request_id"]
        with TemporaryDirectory() as work:
            secret_file = Path(work) / "secret"
            stdout = StringIO()
            call_command("operator_provision_trust", "rotate", installation_id=self.trust.pk,
                         secret_file=secret_file, stdout=stdout)
            updated = secret_file.read_text().strip()
            self.assertNotIn(updated, stdout.getvalue())
            self.assertEqual(secret_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.start().status_code, 401)
        self.machine_secret = updated
        self.assertEqual(self.browser.get(reverse("operator-provision-authorize", args=[rid]), secure=True).status_code, 404)
        self.assertEqual(self.start().status_code, 201)
        self.assertTrue(OperatorOAuthClient.objects.get(pk=self.operator_app.pk).enabled)
