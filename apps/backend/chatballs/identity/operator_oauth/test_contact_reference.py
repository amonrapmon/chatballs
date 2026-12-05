from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from chatballs.conversations.domain_event_test_base import DomainEventTestBase
from chatballs.conversations.models import ConnectionIdentity
from chatballs.conversations.transports.telegram import _normalize
from chatballs.identity.operator_oauth.models import OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import CONTACT_REFERENCE, READ
from chatballs.identity.operator_oauth.test_flow import OperatorOAuthFlowMixin
from chatballs.integrations.models import IntegrationProvider


class TelegramEvidenceTests(SimpleTestCase):
    def test_only_direct_owner_contact_is_proof(self):
        def message(contact_id, **values):
            return _normalize({"update_id": 1, "message": {
                "from": {"id": 42}, "chat": {"id": 42, "type": "private"},
                "contact": {"user_id": contact_id, "phone_number": "+79990000123"}, **values,
            }})
        self.assertTrue(message(42).sender_owns_shared_phone)
        self.assertFalse(message(43).sender_owns_shared_phone)
        self.assertFalse(message(None).sender_owns_shared_phone)
        self.assertFalse(message(42, forward_origin={"type": "user"}).sender_owns_shared_phone)
        self.assertFalse(message(42, chat={"id": -42, "type": "group"}).sender_owns_shared_phone)


@override_settings(CHATBALLS_OPERATOR_OAUTH=True, CHATBALLS_RUNTIME_SURFACE="app")
class ContactReferenceTests(OperatorOAuthFlowMixin, DomainEventTestBase):
    def setUp(self):
        super().setUp()
        self.contact_ref = reverse("conversation-contact-reference",
                                   args=[self.organization.public_id, self.conversation.pk])
        self.operator_app.scopes = [READ, CONTACT_REFERENCE]
        self.operator_app.save(update_fields=["scopes"])
        self.native_login()
        self.token_for_contact = self.access_token(self.params | {"scope": CONTACT_REFERENCE})

    def get_reference(self, url=None, token=None):
        return self.partner.get(url or self.contact_ref, secure=True,
                                HTTP_AUTHORIZATION="Bearer " + (token or self.token_for_contact))

    def test_explicit_scope_tenant_and_revocation(self):
        self.assertEqual(self.get_reference().status_code, 200)
        read_token = self.access_token(self.params | {"scope": READ})
        self.assertEqual(self.get_reference(token=read_token).status_code, 404)
        self.assertEqual(self.get_reference(reverse("conversation-contact-reference",
                         args=[self.organization.public_id, self.foreign_conversation.pk])).status_code, 404)
        for grant in OperatorOAuthGrant.objects.filter(client=self.operator_app):
            grant.revoked = True
            grant.save(update_fields=["revoked"])
        self.assertEqual(self.get_reference().status_code, 404)

    def test_unknown_provenance_never_exports_raw_phone_and_provider_id(self):
        c = self.conversation
        c.contact.phone = "+79990000123"
        c.contact.name = "+79990000123"
        c.contact.save(update_fields=["phone", "name"])
        conn = c.connection
        conn.provider = IntegrationProvider.TELEGRAM
        conn.save(update_fields=["provider"])
        i = ConnectionIdentity.objects.create(contact=c.contact, connection=conn, external_user_id="79991234567",
                                              provider_phone="+79990000123", username="79991234567",
                                              phone_verified_at=timezone.now())
        res = self.get_reference()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["phoneProvenance"], "unknown")
        self.assertIsNone(res.json()["phone"])
        self.assertIsNone(res.json()["providerContactReference"])
        self.assertIsNone(res.json()["displayName"])
        self.assertIsNone(res.json()["username"])
        self.assertIn("no-store", res["Cache-Control"])
        i.owner_shared_phone = "+79990000123"
        i.save(update_fields=["owner_shared_phone"])
        self.assertEqual(self.get_reference().json()["phoneProvenance"], "telegram_sender_owned_share")
        self.assertEqual(self.get_reference().json()["phone"], "+79990000123")
        self.assertEqual(self.get_reference().json()["contactId"], str(c.contact_id))
        c.contact.phone = "+79990000456"
        c.contact.save(update_fields=["phone"])
        self.assertIsNone(self.get_reference().json()["phone"])
