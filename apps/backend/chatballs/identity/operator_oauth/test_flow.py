"""Synthetic integration through the real browser-session and Operator API boundaries."""

import base64
import hashlib
import json
from datetime import timedelta
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.conversations.models import Conversation, Message
from chatballs.identity.auth.totp_utils import _generate_totp_secret, _totp_code
from chatballs.identity.models import AuditEvent, EmployeeRole
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import LOGIN_AUTH_KEY, READ, SEND
from chatballs.identity.sessions import SESSION_STARTED_KEY

CALLBACK = "https://operator-client.example/callback"


class FormValues(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.values = {}
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and "name" in values:
            self.values[values["name"]] = values.get("value", "")
        if tag == "a" and values.get("id") == "operator-oauth-return":
            self.values.update({k: v[0] for k, v in parse_qs(urlsplit(values["href"]).query).items()})


class OperatorOAuthFlowMixin:
    def setUp(self):
        self.password = get_random_string(20)
        self.user.set_password(self.password)
        self.user.save(update_fields=["password"])
        self.secret = get_random_string(48)
        self.operator_app = OperatorOAuthClient.objects.create(
            organization=self.organization, label="Lab operator client", secret_hash=make_password(self.secret),
            redirect_uris=[CALLBACK], scopes=[READ, SEND],
        )
        self.auth_url = reverse("operator-oauth-authorize", args=[self.organization.public_id])
        self.exchange_url = reverse("operator-oauth-token", args=[self.organization.public_id])
        self.connections_url = reverse("operator-oauth-connections", args=[self.organization.public_id])
        self.browser = Client(enforce_csrf_checks=True)
        self.partner = Client(enforce_csrf_checks=True)
        self.verifier = get_random_string(64)
        self.params = {
            "client_id": str(self.operator_app.public_id), "redirect_uri": CALLBACK, "response_type": "code",
            "scope": f"{READ} {SEND}", "state": get_random_string(40),
            "code_challenge": base64.urlsafe_b64encode(
                hashlib.sha256(self.verifier.encode()).digest(),
            ).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }

    def csrf(self):
        return self.browser.cookies["__Host-chatballs-app-csrf"].value

    def native_login(self, *, status=True):
        self.browser.get("/api/v1/auth/session/", secure=True)
        response = self.browser.post(
            "/api/v1/auth/login/", {"email": self.user.email, "password": self.password},
            content_type="application/json", secure=True, HTTP_X_CSRFTOKEN=self.csrf(),
            HTTP_ORIGIN="https://testserver",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIs(response.json()["authenticated"], status)

    def form(self, params=None):
        return self.browser.get(self.auth_url, params or self.params, secure=True)

    def approve(self, form=None, *, decision="allow", header=True):
        values = FormValues(form or self.form()).values
        values["decision"] = decision
        return self.browser.post(
            self.auth_url, values, secure=True, HTTP_ORIGIN="https://testserver",
            **({"HTTP_X_CSRFTOKEN": self.csrf()} if header else {}),
        )

    def code(self, params=None):
        response = self.approve(self.form(params))
        self.assertEqual(response.status_code, 200, response.content)
        return FormValues(response).values["code"]

    def token(self, code, *, secret=None, app=None, **changes):
        authorization = base64.b64encode(
            f"{(app or self.operator_app).public_id}:{secret or self.secret}".encode(),
        ).decode()
        body = {"code": code, "grant_type": "authorization_code", "redirect_uri": CALLBACK,
                "code_verifier": self.verifier, **changes}
        return self.partner.post(
            self.exchange_url, urlencode(body), content_type="application/x-www-form-urlencoded",
            HTTP_AUTHORIZATION=f"Basic {authorization}", secure=True,
        )

    def refresh(self, refresh_token, *, secret=None, operation=None, **changes):
        authorization = base64.b64encode(
            f"{self.operator_app.public_id}:{secret or self.secret}".encode(),
        ).decode()
        body = {"grant_type": "refresh_token", "refresh_token": refresh_token, **changes}
        return self.partner.post(
            self.exchange_url, urlencode(body), content_type="application/x-www-form-urlencoded",
            HTTP_AUTHORIZATION=f"Basic {authorization}", secure=True,
            **({"HTTP_IDEMPOTENCY_KEY": operation} if operation else {}),
        )


    def access_token(self, params=None):
        response = self.token(self.code(params))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["refresh_token"].startswith("cbopr_"))
        return response.json()["access_token"]

    def list(self, token, organization=None):
        url = reverse("conversation-list", args=[(organization or self.organization).public_id])
        return self.partner.get(url, secure=True, HTTP_AUTHORIZATION="Bearer " + token)

    def send(self, token, conversation=None, key=None):
        url = reverse("conversation-messages", args=[self.organization.public_id,
                                                       (conversation or self.conversation).pk])
        return self.partner.post(url, json.dumps({"text": "Synthetic operator reply"}),
                                 secure=True, content_type="application/json", HTTP_AUTHORIZATION="Bearer " + token,
                                 HTTP_IDEMPOTENCY_KEY=str(key or uuid4()))

@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class OperatorOAuthFlowTests(OperatorOAuthFlowMixin, DomainEventTestBase):
    def test_configuration_requires_confidential_client(self):
        url = reverse("operator-oauth-configuration", args=[self.organization.public_id])
        denied = self.partner.get(url, secure=True)
        self.assertEqual(denied.status_code, 401)
        authorization = base64.b64encode(f"{self.operator_app.public_id}:{self.secret}".encode()).decode()
        config = self.partner.get(url, secure=True, HTTP_AUTHORIZATION=f"Basic {authorization}")
        self.assertEqual(config.status_code, 200)
        self.assertEqual(config["Cache-Control"], "no-store")
        self.assertEqual(config.json(), {
            "protocol": "operator-oauth/1.2", "organization_id": str(self.organization.public_id),
            "client_id": str(self.operator_app.public_id), "redirect_uris": [CALLBACK],
            "scopes": [READ, SEND],
            "refresh_recovery": True, "token_revocation": True,
        })
        foreign_url = reverse("operator-oauth-configuration", args=[self.foreign.public_id])
        self.assertEqual(self.partner.get(foreign_url, secure=True,
                                         HTTP_AUTHORIZATION=f"Basic {authorization}").status_code, 401)

    def test_confidential_exchange_and_refresh_return_same_verified_principal(self):
        self.native_login()
        issued = self.token(self.code())
        self.assertEqual(issued.status_code, 200)
        membership = OperatorOAuthGrant.objects.get(client=self.operator_app).membership
        expected = {
            "organization_id": str(self.organization.public_id),
            "client_id": str(self.operator_app.public_id),
            "user_id": str(self.user.pk),
            "membership_id": str(membership.pk),
        }
        self.assertEqual(issued.json()["operator"], expected)
        self.assertEqual(issued.json()["operator_display"], {
            "name": self.user.full_name, "organization": self.organization.name,
        })
        self.assertEqual(issued["Cache-Control"], "no-store")
        refreshed = self.refresh(issued.json()["refresh_token"])
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(refreshed.json()["operator"], expected)
        self.assertNotIn("operator_display", refreshed.json())
        denied = self.refresh(refreshed.json()["refresh_token"], secret=get_random_string(48))
        self.assertEqual(denied.status_code, 401)
        self.assertNotIn("operator", denied.json())

    def test_native_session_to_real_scoped_author_and_audit(self):
        self.native_login()
        token = self.access_token()
        self.assertEqual(self.list(token).status_code, 200)
        key = uuid4()
        reply = self.send(token, key=key)
        self.assertEqual(reply.status_code, 201, reply.content)
        self.assertEqual(self.send(token, key=key).json()["message"]["id"], reply.json()["message"]["id"])
        message = Message.objects.get(pk=reply.json()["message"]["id"])
        self.assertEqual(message.author_user_id, self.user.pk)
        fact = self.conversation.domain_events.get(event_type="PUBLIC_REPLY")
        self.assertEqual(fact.initiated_by_id, self.user.pk)
        self.assertEqual(fact.responsible_id, self.user.pk)
        self.assertEqual(self.list(token, self.foreign).status_code, 404)
        self.assertEqual(self.send(token, self.foreign_conversation).status_code, 404)
        self.assertEqual(self.partner.get(
            reverse("conversation-detail", args=[self.organization.public_id, self.conversation.pk]),
            secure=True, HTTP_AUTHORIZATION="Bearer " + token,
        ).status_code, 404)
        event = AuditEvent.objects.filter(action="identity.operator_oauth_api", actor=self.user).first()
        self.assertEqual(event.object_id, str(self.operator_app.public_id))
        self.assertNotIn(token, repr(event.payload))

    def test_exact_callback_scope_and_binding_checks(self):
        self.native_login()
        for change in (
            {"redirect_uri": CALLBACK + "/other"}, {"scope": "media:write"},
            {"code_challenge_method": "plain"}, {"state": ""},
        ):
            response = self.form(self.params | change)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("Location", response)
        code = self.code()
        self.assertEqual(self.token(code, code_verifier=get_random_string(64)).status_code, 400)
        self.assertEqual(self.token(code, redirect_uri=CALLBACK + "/other").status_code, 400)
        self.assertIn(self.token(code, secret=get_random_string(48)).status_code, {400, 401})
        other = OperatorOAuthClient.objects.create(
            organization=self.organization, label="Different", secret_hash=make_password(self.secret),
            redirect_uris=[CALLBACK], scopes=[READ, SEND],
        )
        self.assertEqual(self.token(code, app=other).status_code, 400)
        self.assertEqual(self.token(code, scope="media:write").status_code, 400)
        response = self.token(code)
        self.assertEqual(response.status_code, 200, response.content)
        token = response.json()["access_token"]
        self.assertEqual(self.token(code).status_code, 400)
        self.assertEqual(self.list(token).status_code, 404)

    def test_revoke_block_expire_and_native_logout_preserves_durable_grant(self):
        self.native_login()
        token = self.access_token(self.params | {"scope": READ})
        self.assertEqual(self.list(token).status_code, 200)
        self.assertEqual(self.send(token).status_code, 404)
        response = self.browser.post(
            self.connections_url, {"application": str(self.operator_app.public_id)},
            secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver",
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.list(token).status_code, 404)
        token = self.access_token()
        self.member.block()
        self.assertEqual(self.list(token).status_code, 404)
        self.member.unblock()
        OperatorOAuthGrant.objects.filter(revoked=False).update(token_expires_at=timezone.now())
        self.assertEqual(self.list(token).status_code, 404)
        token = self.access_token()
        self.browser.post("/api/v1/auth/logout/", {}, content_type="application/json",
                          secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")
        self.assertEqual(self.list(token).status_code, 200)

    def test_consent_csrf_browser_binding_and_disable(self):
        self.native_login()
        form = self.form()
        self.assertEqual(form.status_code, 200)
        values = FormValues(form).values
        values.pop("csrfmiddlewaretoken")
        values["decision"] = "allow"
        self.assertEqual(self.browser.post(self.auth_url, values, secure=True).status_code, 403)
        self.assertEqual(self.approve(form, decision="deny").status_code, 200)
        self.assertFalse(OperatorOAuthGrant.objects.exists())
        self.assertEqual(self.approve(form).status_code, 400)
        form = self.form()
        self.assertEqual(self.approve(form).status_code, 200)
        self.assertEqual(self.approve(form).status_code, 400)
        with override_settings(CHATBALLS_OPERATOR_OAUTH=False):
            self.assertEqual(self.form().status_code, 404)

    def test_json_reauthentication_resumes_only_a_valid_original_request(self):
        def preview(**changes):
            return self.browser.get(
                self.auth_url, {**self.params, **changes}, secure=True, HTTP_ACCEPT="application/json",
            )

        invalid = preview(redirect_uri="https://other.example/callback")
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(invalid.has_header("Location"))
        self.assertEqual(preview().json(), {"error": "authentication_required"})
        self.native_login()
        validated = preview()
        original = validated.json()
        self.assertEqual(original["operator"]["email"], self.user.email)
        session_key = validated.wsgi_request.session.session_key
        Session.objects.filter(session_key=session_key).delete()
        self.assertEqual(preview().status_code, 401)

        def approve(consent):
            return self.browser.post(
                self.auth_url, {"decision": "allow", "consent": consent}, content_type="application/json",
                secure=True, HTTP_ACCEPT="application/json", HTTP_X_CSRFTOKEN=self.csrf(),
                HTTP_ORIGIN="https://testserver",
            )

        self.assertEqual(approve(original["consent"]).json(), {"error": "authentication_required"})
        self.assertFalse(OperatorOAuthGrant.objects.exists())
        self.native_login()
        fresh = preview().json()
        self.assertEqual(fresh["callback"], CALLBACK)
        response = approve(fresh["consent"])
        self.assertEqual(response.status_code, 200)
        params = parse_qs(urlsplit(response.json()["callback"]).query)
        self.assertEqual(params["state"], [self.params["state"]])
        self.assertEqual(self.token(params["code"][0]).status_code, 200)
        self.assertEqual(approve(fresh["consent"]).status_code, 400)

    def old_native_login(self, *, oauth_enabled, totp=False):
        old = timezone.now() - timedelta(days=120)
        if totp:
            self.user.totp_secret = _generate_totp_secret()
            self.user.totp_enabled = True
            self.user.save(update_fields=["totp_secret", "totp_enabled"])
        # A session issued 120 days ago, kept alive by normal native activity.
        # Leave native cookie settings untouched.
        with (override_settings(CHATBALLS_OPERATOR_OAUTH=oauth_enabled),
              patch("django.utils.timezone.now", return_value=old),
              patch("time.time", return_value=old.timestamp()),
              patch("chatballs.identity.operator_oauth.policy.time", return_value=old.timestamp())):
            self.native_login(status=not totp)
            if totp:
                response = self.browser.post(
                    "/api/v1/auth/totp/verify/", {"code": _totp_code(self.user.totp_secret)},
                    content_type="application/json", secure=True, HTTP_X_CSRFTOKEN=self.csrf(),
                    HTTP_ORIGIN="https://testserver",
                )
                self.assertEqual(response.status_code, 200, response.content)
        key = self.browser.cookies["__Host-chatballs-app-session"].value
        for elapsed_days in range(7, 120, 7):
            with patch("django.utils.timezone.now", return_value=old + timedelta(days=elapsed_days)):
                self.assertTrue(self.browser.get("/api/v1/auth/session/", secure=True).json()["authenticated"])
        self.assertEqual(self.browser.cookies["__Host-chatballs-app-session"].value, key)
        session = Session.objects.get(session_key=key)
        self.assertGreater(session.expire_date, timezone.now())
        self.assertEqual(session.get_decoded()[SESSION_STARTED_KEY], old.isoformat())
        self.assertEqual(LOGIN_AUTH_KEY in session.get_decoded(), oauth_enabled)
        return key

    def test_pre_feature_native_session_four_months_old_can_consent_without_new_login(self):
        session_key = self.old_native_login(oauth_enabled=False)
        preview = self.browser.get(self.auth_url, self.params, secure=True, HTTP_ACCEPT="application/json")
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(preview.json()["operator"]["email"], self.user.email)
        self.assertFalse(OperatorOAuthGrant.objects.exists())  # GET does not grant anything.
        issued = self.token(self.code())
        self.assertEqual(issued.status_code, 200, issued.content)
        self.assertEqual(issued.json()["operator"]["membership_id"], str(self.member.pk))
        refreshed = self.refresh(issued.json()["refresh_token"])
        self.assertEqual(refreshed.status_code, 200, refreshed.content)
        self.assertEqual(self.list(refreshed.json()["access_token"]).status_code, 200)
        self.assertEqual(self.browser.cookies["__Host-chatballs-app-session"].value, session_key)
        self.assertNotIn(LOGIN_AUTH_KEY, Session.objects.get(session_key=session_key).get_decoded())
        Session.objects.filter(session_key=session_key).update(expire_date=timezone.now())
        self.assertEqual(self.form().status_code, 401)
        self.assertEqual(self.list(refreshed.json()["access_token"]).status_code, 200)
        self.assertEqual(self.refresh(refreshed.json()["refresh_token"]).status_code, 200)

    def test_old_native_totp_proof_is_valid_until_security_changes(self):
        self.old_native_login(oauth_enabled=True, totp=True)
        token = self.access_token()
        self.assertEqual(self.list(token).status_code, 200)
        form = self.form()
        self.user.totp_secret = _generate_totp_secret()
        self.user.save(update_fields=["totp_secret"])
        self.assertEqual(self.form().status_code, 401)
        self.assertEqual(self.approve(form).status_code, 401)
        self.assertEqual(self.list(token).status_code, 404)

    def test_legacy_totp_session_without_session_proof_requires_native_authentication(self):
        self.old_native_login(oauth_enabled=False, totp=True)
        self.assertTrue(self.browser.get("/api/v1/auth/session/", secure=True).json()["authenticated"])
        self.assertEqual(self.form().status_code, 401)
        self.assertFalse(OperatorOAuthGrant.objects.exists())

    def test_pending_totp_does_not_authorize_then_valid_login_does(self):
        self.user.totp_secret = _generate_totp_secret()
        self.user.totp_enabled = True
        self.user.save(update_fields=["totp_secret", "totp_enabled"])
        self.native_login(status=False)
        self.assertEqual(self.form().status_code, 401)
        response = self.browser.post(
            "/api/v1/auth/totp/verify/", {"code": _totp_code(self.user.totp_secret)},
            content_type="application/json", secure=True, HTTP_X_CSRFTOKEN=self.csrf(),
            HTTP_ORIGIN="https://testserver",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.list(self.access_token()).status_code, 200)

    def test_role_changes_are_observed_in_existing_conversation_policy(self):
        hidden = Conversation.objects.create(
            organization=self.organization, connection=self.connection, channel=self.conversation.channel,
            contact=self.conversation.contact, group=self.group,
        )
        self.native_login()
        token = self.access_token()
        def ids():
            return {row["id"] for row in self.list(token).json()["items"]}

        self.assertIn(hidden.pk, ids())
        self.member.role = EmployeeRole.EMPLOYEE
        self.member.save(update_fields=["role"])
        self.assertNotIn(hidden.pk, ids())
        self.assertEqual(self.send(token, hidden).status_code, 404)

    def test_client_rotation_and_origin_session_teardown_invalidate_active_grants(self):
        self.native_login()
        code = self.code()
        token = self.access_token()
        self.operator_app.revision += 1
        self.operator_app.save(update_fields=["revision"])
        self.assertEqual(self.list(token).status_code, 404)
        self.assertEqual(self.token(code).status_code, 400)
        token = self.access_token()
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertEqual(self.list(token).status_code, 404)

    def test_session_binding_and_expired_code(self):
        self.native_login()
        form = self.form()
        self.browser.post("/api/v1/auth/logout/", {}, content_type="application/json",
                          secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")
        self.native_login()
        stale = FormValues(form).values | {"decision": "allow", "csrfmiddlewaretoken": self.csrf()}
        self.assertEqual(self.browser.post(
            self.auth_url, stale, secure=True, HTTP_ORIGIN="https://testserver",
        ).status_code, 400)
        code = self.code()
        OperatorOAuthGrant.objects.update(code_expires_at=timezone.now())
        self.assertEqual(self.token(code).status_code, 400)
