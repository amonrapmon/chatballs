"""Access to stored contact avatars follows the delegated operator's live conversation policy."""
import base64
from tempfile import TemporaryDirectory

from django.test import override_settings
from django.urls import reverse

from chatballs.conversations.contact_avatars import store_contact_avatar
from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.conversations.models import Contact, Conversation
from chatballs.identity.models import EmployeeRole
from chatballs.identity.operator_oauth.test_flow import OperatorOAuthFlowMixin
from chatballs.tenancy.database import tenant_atomic

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aPagAAAAASUVORK5CYII="
)


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class OperatorAvatarTest(OperatorOAuthFlowMixin, DomainEventTestBase):
    def test_only_stored_avatar_of_visible_contact_served_and_revocation_applies(self):
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=media))

        def fetch(org_id, contact_id, token):
            url = reverse("conversation-client-avatar", args=[org_id, contact_id])
            return self.partner.get(url, secure=True, HTTP_AUTHORIZATION="Bearer " + token,
                                    HTTP_ACCEPT="image/png, application/json;q=0.1")

        contact = self.conversation.contact
        hidden = Contact.objects.create(organization=self.organization, name="Synthetic hidden contact")
        Conversation.objects.create(
            organization=self.organization, connection=self.connection, channel=self.conversation.channel,
            contact=hidden, group=self.group,
        )
        with tenant_atomic(self.organization.pk):
            self.assertTrue(store_contact_avatar(contact, content=PNG, source="fixture"))
            self.assertTrue(store_contact_avatar(hidden, content=PNG, source="fixture"))
        with tenant_atomic(self.foreign.pk):
            self.assertTrue(store_contact_avatar(self.foreign_conversation.contact, content=PNG, source="fixture"))
        self.member.role = EmployeeRole.EMPLOYEE
        self.member.save(update_fields=["role"])
        self.native_login()
        token = self.access_token()
        response = fetch(self.organization.public_id, contact.pk, token)
        self.assertEqual(response.status_code, 200, response.content if not response.streaming else None)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(b"".join(response.streaming_content), PNG)

        self.assertEqual(fetch(self.organization.public_id, hidden.pk, token).status_code, 404)
        self.assertEqual(fetch(self.organization.public_id, self.foreign_conversation.contact_id, token).status_code, 404)
        self.assertEqual(fetch(self.foreign.public_id, self.foreign_conversation.contact_id, token).status_code, 404)

        self.browser.post("/api/v1/auth/logout/", {}, content_type="application/json",
                          secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver")
        self.assertEqual(fetch(self.organization.public_id, contact.pk, token).status_code, 200)
        self.native_login()
        self.assertEqual(self.browser.post(
            self.connections_url, {"application": str(self.operator_app.public_id)},
            secure=True, HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="https://testserver",
        ).status_code, 303)
        self.assertEqual(fetch(self.organization.public_id, contact.pk, token).status_code, 404)
