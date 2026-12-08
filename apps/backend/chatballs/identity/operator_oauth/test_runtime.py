"""Transactional conformance with isolated data and explicit runtime-role RLS."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from asgiref.sync import async_to_sync, sync_to_async
from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.db import close_old_connections, connection
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.conversations.realtime import notify_conversation_changed
from chatballs.conversations.routing import websocket_urlpatterns
from chatballs.identity.operator_oauth.models import OperatorOAuthClient, OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import READ, REALTIME
from chatballs.identity.operator_oauth.test_flow import OperatorOAuthFlowMixin
from chatballs.tenancy.database import tenant_atomic


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app",
                   CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
class OperatorOAuthRuntimeTests(OperatorOAuthFlowMixin, TransactionTestCase):
    def setUp(self):
        DomainEventTestBase.setUpTestData.__func__(type(self))
        super().setUp()

    def test_runtime_postgres_role_and_rls(self):
        self.native_login()
        with connection.cursor() as cursor:
            cursor.execute("SET ROLE chatballs_runtime_app")
        try:
            self.assertFalse(OperatorOAuthClient.objects.exists())
            token = self.access_token()
            self.assertEqual(self.list(token).status_code, 200)
            result = self.send(token)
            self.assertEqual(result.status_code, 201, result.content)
            with tenant_atomic(self.foreign.pk):
                self.assertFalse(OperatorOAuthGrant.objects.exists())
        finally:
            with connection.cursor() as cursor:
                cursor.execute("RESET ROLE")

    def test_parallel_exchange_at_most_one_token(self):
        self.native_login()
        code = self.code()
        rendezvous = Barrier(2, timeout=5)

        def exchange():
            close_old_connections()
            try:
                rendezvous.wait()
                return self.token(code)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(exchange) for _ in range(2)]
            results = [job.result(timeout=12) for job in jobs]
        self.assertEqual(sorted(r.status_code for r in results), [200, 400])
        issued = next(r.json()["access_token"] for r in results if r.status_code == 200)
        self.assertEqual(self.list(issued).status_code, 404)

    def test_parallel_refresh_revokes_entire_family_on_confirmed_replay(self):
        self.native_login()
        original = self.token(self.code()).json()
        rendezvous = Barrier(2, timeout=5)

        def exchange():
            close_old_connections()
            try:
                rendezvous.wait()
                return self.refresh(original["refresh_token"])
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(exchange) for _ in range(2)]
            results = [job.result(timeout=12) for job in jobs]
        self.assertEqual(sorted(r.status_code for r in results), [200, 400])
        winner = next(r.json() for r in results if r.status_code == 200)
        self.assertEqual(self.list(winner["access_token"]).status_code, 404)
        self.assertEqual(self.refresh(winner["refresh_token"]).status_code, 400)

    def test_backend_realtime_watch_scope_and_idle_revocation(self):
        self.operator_app.scopes = [READ, REALTIME]
        self.operator_app.save(update_fields=["scopes"])
        self.native_login()
        read_only = self.access_token(self.params | {"scope": READ})
        issued = self.token(self.code(self.params | {"scope": f"{READ} {REALTIME}"})).json()
        scoped = issued["access_token"]
        csrf = self.csrf()

        async def socket(token, organization, *, browser_origin=False, plaintext=False):
            url = f"/ws/organizations/{organization.public_id}/conversations/"
            headers = [] if plaintext else [(b"x-forwarded-proto", b"https")]
            headers += [(b"authorization", ("Bearer " + token).encode()), (b"host", b"testserver")]
            if browser_origin:
                headers += [(b"origin", b"https://foreign.test")]
            communicator = WebsocketCommunicator(URLRouter(websocket_urlpatterns), url, headers=headers)
            return communicator, await communicator.connect()

        async def run():
            for token, org, params in (
                (read_only, self.organization, {}), (scoped, self.foreign, {}),
                (scoped, self.organization, {"browser_origin": True}), (scoped, self.organization, {"plaintext": True}),
            ):
                communicator, connected = await socket(token, org, **params)
                self.assertFalse(connected[0])
                await communicator.disconnect()
            bounded, connected = await socket(scoped, self.organization)
            self.assertTrue(connected[0])
            await bounded.send_to(bytes_data=b"x")
            self.assertEqual((await bounded.receive_output(timeout=2))["code"], 1009)
            await bounded.disconnect()
            client, connected = await socket(scoped, self.organization)
            self.assertTrue(connected[0])
            await client.send_json_to({"type": "watch", "conversationId": self.foreign_conversation.pk})
            self.assertTrue(await client.receive_nothing(timeout=0.1))
            await client.send_json_to({"type": "watch", "conversationId": self.conversation.pk})
            self.assertEqual((await client.receive_json_from())["type"], "watching")
            await sync_to_async(notify_conversation_changed, thread_sensitive=True)(
                self.conversation.pk, organization_id=self.organization.pk,
            )
            events = [await client.receive_json_from(), await client.receive_json_from()]
            self.assertEqual({e["type"] for e in events}, {"conversation.changed", "inbox.changed"})
            replacement = (await database_sync_to_async(self.refresh)(issued["refresh_token"])).json()
            self.assertEqual((await client.receive_output(timeout=2))["code"], 4403)
            await client.disconnect()
            client, connected = await socket(replacement["access_token"], self.organization)
            self.assertTrue(connected[0])
            await client.send_json_to({"type": "watch", "conversationId": self.conversation.pk})
            self.assertEqual((await client.receive_json_from())["type"], "watching")
            self.assertEqual((await database_sync_to_async(self.list)(replacement["access_token"])).status_code, 200)
            res = await database_sync_to_async(self.browser.post)(
                reverse("operator-oauth-connections", args=[self.organization.public_id]),
                {"application": str(self.operator_app.public_id)}, secure=True,
                HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN="https://testserver",
            )
            self.assertEqual(res.status_code, 303)
            self.assertEqual((await client.receive_output(timeout=2))["code"], 4403)
            await client.disconnect()
            rejected, connected = await socket(replacement["access_token"], self.organization)
            self.assertFalse(connected[0])
            await rejected.disconnect()

        with patch("chatballs.conversations.delegated_events.REVALIDATE_SECONDS", 0.1):
            async_to_sync(run)()

    def test_confidential_exchange_rejects_browser_credentials(self):
        self.native_login()
        code = self.code()
        browser = Client()
        response = browser.post(self.exchange_url, {"code": code}, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.token(code).status_code == 200)
