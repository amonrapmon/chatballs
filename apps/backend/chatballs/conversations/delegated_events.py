"""A backend-only authentication path for the existing conversation invalidations."""

import asyncio
from contextlib import suppress

from channels.db import database_sync_to_async
from django.db import DatabaseError

from chatballs.conversations.consumers import NOT_A_MEMBER_CLOSE, ConversationEventsConsumer
from chatballs.conversations.realtime import (
    CONVERSATION_EVENT,
    INBOX_EVENT,
    conversation_group,
    inbox_group,
)
from chatballs.http.ws_middleware import _header, _is_secure
from chatballs.identity.audit import record_audit_event
from chatballs.identity.operator_oauth.policy import REALTIME, TOKEN, enabled
from chatballs.identity.operator_oauth.protocol import digest
from chatballs.identity.operator_oauth.resource import live_grant
from chatballs.tenancy.database import tenant_atomic
from chatballs.tenancy.lookup import organization_by_public_id

REVALIDATE_SECONDS = 10


def operator_websocket(native):
    async def route(scope, receive, send):
        headers = scope.get("headers", ())
        raw = _header(scope, b"authorization").decode("latin-1")
        scheme, _, token = raw.partition(" ")
        if scheme.lower() != "bearer" or not token.startswith("cbop_"):
            return await native(scope, receive, send)
        if (
            not enabled() or not _is_secure(scope) or not TOKEN.fullmatch(token)
            or _header(scope, b"origin") or _header(scope, b"cookie") or scope.get("query_string")
            or sum(key.lower() == b"authorization" for key, _ in headers) != 1
        ):
            await send({"type": "websocket.close", "code": NOT_A_MEMBER_CLOSE})
            return None
        return await DelegatedEventsConsumer.as_asgi()(
            {**scope, "operator_token_digest": digest(token),
             "headers": [(key, value) for key, value in headers if key.lower() != b"authorization"]},
            receive, send,
        )
    return route


class DelegatedEventsConsumer(ConversationEventsConsumer):
    """Reuse the ordinary watch visibility rule, never the personal/notification groups."""

    async def connect(self):
        self.watched = None
        self.organization_id = None
        self.watchdog = None
        self.closed = False
        binding = await self._authorize_connect()
        if binding is None:
            await self.close(code=NOT_A_MEMBER_CLOSE)
            return
        self.organization_id, self.membership_id, self.user_id = binding
        await self.channel_layer.group_add(inbox_group(self.organization_id), self.channel_name)
        await self.accept()
        self.watchdog = asyncio.create_task(self._check_idle())

    async def disconnect(self, code):
        if self.watchdog is not None:
            self.watchdog.cancel()
            with suppress(asyncio.CancelledError):
                await self.watchdog
        if self.organization_id is not None:
            await self.channel_layer.group_discard(inbox_group(self.organization_id), self.channel_name)
        if self.watched is not None:
            await self.channel_layer.group_discard(self.watched, self.channel_name)

    async def _check_idle(self):
        while not self.closed:
            await asyncio.sleep(REVALIDATE_SECONDS)
            if not await self._ensure_live():
                return

    async def _ensure_live(self):
        if self.closed or self.organization_id is None:
            return False
        try:
            if await self._still_live():
                return not self.closed
        except DatabaseError:
            pass
        if not self.closed:
            self.closed = True
            await self.close(code=NOT_A_MEMBER_CLOSE)
        return False

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if bytes_data is not None or (text_data is not None and len(text_data) > 1024):
            self.closed = True
            await self.close(code=1009)
            return
        try:
            await super().receive(text_data=text_data, bytes_data=bytes_data, **kwargs)
        except ValueError:
            self.closed = True
            await self.close(code=1007)

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict) or not await self._ensure_live():
            return
        if content.get("type") == "watch":
            if self.watched is not None:
                await self.channel_layer.group_discard(self.watched, self.channel_name)
                self.watched = None
            conversation_id = content.get("conversationId")
            if type(conversation_id) is int and 0 < conversation_id < 2**63 and await self._may_watch(conversation_id):
                if not await self._ensure_live():
                    return
                self.watched = conversation_group(conversation_id)
                await self.channel_layer.group_add(self.watched, self.channel_name)
                await self.send_json({"type": "watching", "conversationId": conversation_id})

    async def fanout(self, event):
        payload = event["payload"]
        kind = payload.get("type")
        if kind not in {INBOX_EVENT, CONVERSATION_EVENT} or not await self._ensure_live():
            return
        if kind == INBOX_EVENT:
            await self.send_json({"type": INBOX_EVENT})
            return
        conversation_id = payload.get("conversationId")
        if self.watched is not None and self.watched == conversation_group(conversation_id):
            if await self._may_watch(conversation_id) and await self._ensure_live():
                await self.send_json({"type": CONVERSATION_EVENT, "conversationId": conversation_id})
            else:
                await self.channel_layer.group_discard(self.watched, self.channel_name)
                self.watched = None

    @database_sync_to_async
    def _authorize_connect(self):
        if not enabled():
            return None
        org = organization_by_public_id(self.scope["url_route"]["kwargs"]["organization_public_id"])
        if org is None:
            return None
        with tenant_atomic(org.pk):
            grant = live_grant(org.pk, self.scope["operator_token_digest"], REALTIME)
            if grant is None:
                return None
            user = grant.membership.user
            record_audit_event(
                action="identity.operator_oauth_realtime_connected", actor=user, organization=org,
                object_type="OperatorOAuthClient", object_id=str(grant.client.public_id),
            )
            return org.pk, grant.membership_id, user.pk

    @database_sync_to_async
    def _still_live(self):
        if not enabled():
            return False
        with tenant_atomic(self.organization_id):
            grant = live_grant(self.organization_id, self.scope["operator_token_digest"], REALTIME)
            return grant is not None and grant.membership_id == self.membership_id
