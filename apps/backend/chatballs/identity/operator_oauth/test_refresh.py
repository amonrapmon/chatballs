from datetime import timedelta
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.test import override_settings
from django.utils import timezone
from django.utils.crypto import get_random_string

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant, OperatorOAuthRefresh
from chatballs.identity.operator_oauth.policy import READ
from chatballs.identity.operator_oauth.test_flow import OperatorOAuthFlowMixin


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class OAuthRefreshTests(OperatorOAuthFlowMixin, DomainEventTestBase):
    def issue(self, params=None):
        self.native_login()
        res = self.token(self.code(params))
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_long_shift_rotates_access_and_refresh_without_consent(self):
        grant = self.issue(self.params | {"scope": READ})
        started = timezone.now()
        family = OperatorOAuthGrant.objects.get()
        for i in range(1, 25):
            with patch("django.utils.timezone.now", return_value=started + timedelta(minutes=25 * i)):
                old = grant
                res = self.refresh(grant["refresh_token"])
                self.assertEqual(res.status_code, 200, res.content)
                grant = res.json()
                self.assertEqual(grant["scope"], READ)
                self.assertEqual(self.list(old["access_token"]).status_code, 404)
                self.assertEqual(self.list(grant["access_token"]).status_code, 200)
                self.assertEqual(self.send(grant["access_token"]).status_code, 404)
        family.refresh_from_db()
        self.assertEqual(family.rotations, 24)
        self.assertEqual(OperatorOAuthRefresh.objects.count(), 0)
        self.assertFalse(OperatorOAuthRefresh.objects.filter(digest=grant["refresh_token"]).exists())
        self.assertIsNone(family.authorization_expires_at)
        with patch("django.utils.timezone.now", return_value=started + timedelta(days=14)):
            self.assertEqual(self.refresh(grant["refresh_token"]).status_code, 200)

    def test_replay_revokes_current_generation_but_invalid_client_cannot_revoke(self):
        initial = self.issue()
        one = self.refresh(initial["refresh_token"]).json()
        self.assertTrue(one["refresh_token"].startswith("cbopr_"))
        self.assertIn(self.refresh(initial["refresh_token"], secret=get_random_string(48)).status_code, {400, 401})
        self.assertEqual(self.list(one["access_token"]).status_code, 200)
        self.assertEqual(self.refresh(one["refresh_token"], scope="media:write").status_code, 400)
        self.assertEqual(self.list(one["access_token"]).status_code, 200)
        self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)
        self.assertEqual(self.list(one["access_token"]).status_code, 404)
        self.assertEqual(self.refresh(one["refresh_token"]).status_code, 400)

    def test_idle_expiry_block_and_client_disable_deny_refresh_but_logout_does_not(self):
        initial = self.issue()
        end = OperatorOAuthGrant.objects.get().idle_expires_at
        with patch("django.utils.timezone.now", return_value=end):
            self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)
        self.member.block()
        self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)
        self.member.unblock()
        self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)
        initial = self.issue()
        self.operator_app.enabled = False
        self.operator_app.save(update_fields=["enabled"])
        self.assertIn(self.refresh(initial["refresh_token"]).status_code, {400, 401})
        self.operator_app.enabled = True
        self.operator_app.save(update_fields=["enabled"])
        self.browser.post("/api/v1/auth/logout/", {}, content_type="application/json",
                          secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")
        self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 200)

    def test_durable_grant_outlives_original_session_but_password_change_revokes(self):
        self.native_login()
        deadline = timezone.now() + timedelta(minutes=4)
        Session.objects.filter(session_key=self.browser.cookies["__Host-chatballs-app-session"].value).update(
            expire_date=deadline,
        )
        initial = self.token(self.code()).json()
        self.assertEqual(initial["expires_in"], 300)
        self.assertIsNone(OperatorOAuthGrant.objects.get().authorization_expires_at)
        with patch("django.utils.timezone.now", return_value=deadline + timedelta(seconds=1)):
            current = self.refresh(initial["refresh_token"]).json()
            self.assertEqual(current["expires_in"], 300)
            self.assertEqual(self.list(current["access_token"]).status_code, 200)
            self.user.set_password(get_random_string(24))
            self.user.save(update_fields=["password"])
            self.assertEqual(self.refresh(current["refresh_token"]).status_code, 400)
            self.assertEqual(self.list(current["access_token"]).status_code, 404)

    def test_existing_short_lived_grant_is_not_promoted(self):
        self.native_login()
        code = self.code()
        OperatorOAuthGrant.objects.update(security_stamp="")
        initial = self.token(code).json()
        family = OperatorOAuthGrant.objects.get()
        self.assertIsNotNone(family.authorization_expires_at)
        self.assertEqual(family.security_stamp, "")
        with patch("django.utils.timezone.now", return_value=family.idle_expires_at):
            self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)

    def test_original_code_replay_revokes_a_family_in_the_access_idle_gap(self):
        self.native_login()
        code = self.code()
        initial = self.token(code).json()
        now = timezone.now()
        OperatorOAuthGrant.objects.update(code_expires_at=now, token_expires_at=now)
        self.assertEqual(self.token(code).status_code, 400)
        self.assertTrue(OperatorOAuthGrant.objects.get().revoked)
        self.assertEqual(self.refresh(initial["refresh_token"]).status_code, 400)

    def test_exact_operation_recovers_after_lost_response_then_original_access_has_expired(self):
        initial = self.issue()
        operation = "S" * 43
        first = self.refresh(initial["refresh_token"], operation=operation)
        again = self.refresh(initial["refresh_token"], operation=operation)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(again.status_code, 200)
        pair = first.json()
        self.assertEqual(again.json()["refresh_token"], pair["refresh_token"])
        self.assertEqual(again.json()["access_token"], pair["access_token"])
        self.assertEqual(OperatorOAuthGrant.objects.get().rotations, 1)
        self.assertEqual(OperatorOAuthRefresh.objects.count(), 0)
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=1)):
            recovered = self.refresh(initial["refresh_token"], operation=operation)
            self.assertEqual(recovered.status_code, 200)
            self.assertEqual(recovered.json()["expires_in"], 0)
            self.assertEqual(self.refresh(recovered.json()["refresh_token"], operation="V" * 43).status_code, 200)

    def test_other_operation_on_consumed_refresh_revokes(self):
        initial = self.issue()
        first = self.refresh(initial["refresh_token"], operation="S" * 43)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.refresh(initial["refresh_token"], operation="V" * 43).status_code, 400)
        self.assertEqual(self.list(first.json()["access_token"]).status_code, 404)

    def test_client_revoke_after_rotation_is_idempotent_and_requires_matching_client(self):
        import base64
        from urllib.parse import urlencode

        initial = self.issue()
        pair = self.refresh(initial["refresh_token"], operation="S" * 43).json()
        def revoke(secret):
            basic = base64.b64encode(f"{self.operator_app.public_id}:{secret}".encode()).decode()
            return self.partner.post(
                self.exchange_url.replace("/token/", "/revoke/"),
                urlencode({"token": initial["refresh_token"], "token_type_hint": "refresh_token"}),
                content_type="application/x-www-form-urlencoded", HTTP_AUTHORIZATION=f"Basic {basic}", secure=True,
            )
        self.assertEqual(revoke("wrong" * 10).status_code, 401)
        self.assertEqual(self.list(pair["access_token"]).status_code, 200)
        self.assertEqual(revoke(self.secret).status_code, 200)
        self.assertEqual(revoke(self.secret).status_code, 200)
        self.assertEqual(self.list(pair["access_token"]).status_code, 404)
        self.assertEqual(self.refresh(pair["refresh_token"]).status_code, 400)

    @override_settings(CHATBALLS_OPERATOR_OAUTH_ABSOLUTE_SECONDS=7200, CHATBALLS_OPERATOR_OAUTH_IDLE_SECONDS=3600)
    def test_configured_absolute_deadline_cannot_slide(self):
        pair = self.issue()
        family = OperatorOAuthGrant.objects.get()
        self.assertEqual(family.authorization_expires_at - family.authorized_at, timedelta(hours=2))
        with patch("django.utils.timezone.now", return_value=family.authorized_at + timedelta(minutes=55)):
            self.assertEqual(self.refresh(pair["refresh_token"]).status_code, 200)
        family.refresh_from_db()
        self.assertEqual(family.authorization_expires_at - family.authorized_at, timedelta(hours=2))

    def test_more_than_256_rotations_constant_storage(self):
        pair = self.issue()
        start = timezone.now()
        cached_client = self.operator_app
        cached_client.client_id = str(cached_client.public_id)

        def test_client_password(secret, encoded):
            # Keep validation behavior but avoid 257 repeated expensive hashes.
            return secret == self.secret and encoded == cached_client.secret_hash

        with patch("chatballs.identity.operator_oauth.protocol.check_password", side_effect=test_client_password):
            for i in range(1, 259):
                with patch("django.utils.timezone.now", return_value=start + timedelta(minutes=5 * i)):
                    # Real rate limiting remains enabled; distinct synthetic minutes
                    # match the spacing of five-minute access credentials.
                    with patch("chatballs.identity.operator_oauth.views.time", return_value=start.timestamp() + 300 * i):
                        result = self.refresh(pair["refresh_token"])
                    self.assertEqual(result.status_code, 200)
                    pair = result.json()
        self.assertEqual(OperatorOAuthGrant.objects.get().rotations, 258)
        self.assertEqual(OperatorOAuthRefresh.objects.count(), 0)
