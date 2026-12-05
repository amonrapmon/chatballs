from django.db import connection
from django.test import override_settings
from django.urls import reverse

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.identity.models import EmployeeRole
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import READ
from chatballs.identity.operator_oauth.test_flow import CALLBACK, OperatorOAuthFlowMixin


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class OAuthManagementTests(OperatorOAuthFlowMixin, DomainEventTestBase):
    def admin(self, action="list", client=None, *, org=None):
        args = [(org or self.organization).public_id]
        if client:
            args.append(client.public_id)
        return reverse(f"operator-oauth-admin-{action}", args=args)

    def json_call(self, method, url, data, **extra):
        return getattr(self.browser, method)(
            url, data, secure=True, content_type="application/json", HTTP_X_CSRFTOKEN=self.csrf(),
            HTTP_ORIGIN="https://testserver", HTTP_ACCEPT="application/json", **extra,
        )

    def test_admin_registration_rotation_configuration_and_isolation(self):
        self.native_login()
        body = {"label": "Browser integration", "redirectUris": [CALLBACK], "scopes": [READ], "enabled": True}
        response = self.json_call("post", self.admin(), body)
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        client = OperatorOAuthClient.objects.get(public_id=data["application"]["id"])
        self.assertNotEqual(data["secret"], client.secret_hash)
        self.assertNotIn(data["secret"], self.browser.get(self.admin(), secure=True).content.decode())
        self.assertEqual(self.json_call("post", self.admin("rotate", client), {"revision": 0}).status_code, 409)
        rotation = self.json_call("post", self.admin("rotate", client), {"revision": 1})
        self.assertEqual(rotation.status_code, 200)
        self.assertNotEqual(rotation.json()["secret"], data["secret"])
        saved = self.json_call("patch", self.admin("config", client), body | {"revision": 2, "enabled": False})
        self.assertEqual(saved.status_code, 200)
        self.assertFalse(saved.json()["application"]["enabled"])
        self.assertNotIn("secret", saved.json())
        self.assertEqual(self.browser.get(self.admin(org=self.foreign), secure=True).status_code, 404)
        self.member.role = EmployeeRole.EMPLOYEE
        self.member.save(update_fields=["role"])
        self.assertEqual(self.browser.get(self.admin(), secure=True).status_code, 404)
        self.assertEqual(self.json_call("post", self.admin(), body).status_code, 404)

    def test_admin_bulk_revocation_and_bearer_cannot_manage(self):
        self.native_login()
        issued = self.token(self.code()).json()
        token = issued["access_token"]
        self.assertEqual(self.partner.get(
            self.admin(), secure=True, HTTP_AUTHORIZATION="Bearer " + token,
        ).status_code, 404)
        data = self.browser.get(self.admin("grants", self.operator_app), secure=True).json()["items"]
        self.assertEqual(len(data), 1)
        self.assertNotIn("session_reference", data[0])
        grant = OperatorOAuthGrant.objects.get()
        endpoint = reverse("operator-oauth-admin-revoke", args=[
            self.organization.public_id, self.operator_app.public_id, grant.pk,
        ])
        self.assertEqual(self.browser.post(endpoint, secure=True).status_code, 403)
        self.assertEqual(self.json_call("post", endpoint, {}).status_code, 200)
        self.assertEqual(self.refresh(issued["refresh_token"]).status_code, 400)

    def test_admin_registration_as_non_owner_database_role(self):
        self.native_login()
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE chatballs_runtime_app")
        try:
            response = self.json_call("post", self.admin(), {
                "label": "Scoped application", "redirectUris": [CALLBACK], "scopes": [READ], "enabled": True,
            })
            self.assertEqual(response.status_code, 201, response.content)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("RESET ROLE")

    def test_native_json_consent_requires_csrf_and_never_redirects_automatically(self):
        self.native_login()
        preview = self.browser.get(self.auth_url, self.params, secure=True, HTTP_ACCEPT="application/json")
        self.assertEqual(preview.status_code, 200)
        body = {"consent": preview.json()["consent"], "decision": "allow"}
        self.assertEqual(self.browser.post(self.auth_url, body, secure=True, content_type="application/json").status_code, 403)
        approved = self.json_call("post", self.auth_url, body)
        self.assertEqual(approved.status_code, 200)
        self.assertNotIn("Location", approved)
        self.assertTrue(approved.json()["callback"].startswith(CALLBACK + "?"))
