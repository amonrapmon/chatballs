from rest_framework.request import Request
from rest_framework.response import Response

from chatballs.conversations.contact_reference import normalize_owner_phone
from chatballs.conversations.models import ConnectionIdentity, Conversation
from chatballs.conversations.view_base import ConversationViewBase
from chatballs.identity.operator_oauth.resource import OPERATOR_AUTHENTICATION
from chatballs.integrations.models import IntegrationProvider


def safe_label(value: str) -> str | None:
    if not value or sum(char.isdecimal() for char in value) >= 7 or "@" in value:
        return None
    return value


class ContactReferenceView(ConversationViewBase):
    authentication_classes = OPERATOR_AUTHENTICATION

    def get(self, request: Request, conversation_id: int) -> Response:
        try:
            if getattr(request._request, "delegated_operator_grant", None) is None:
                raise Conversation.DoesNotExist
            conversation = self._conversation(request, conversation_id)
            contact = conversation.contact
            if (contact is None or contact.organization_id != self._org(request).pk
                    or contact.merged_into_id is not None):
                raise Conversation.DoesNotExist
        except Conversation.DoesNotExist:
            return Response({"detail": "Not found"}, status=404, headers={"Cache-Control": "no-store"})

        connection = conversation.connection
        provider = connection.provider if connection is not None else "UNKNOWN"
        identities = [
            *ConnectionIdentity.objects.filter(
                contact_id=contact.id, organization_id=contact.organization_id,
                connection_id=conversation.connection_id,
            ).order_by("id")[:2]
        ] if connection is not None else []
        if conversation.route_external_user_id:
            identities = [
                *ConnectionIdentity.objects.filter(
                    contact_id=contact.id, organization_id=contact.organization_id,
                    connection_id=conversation.connection_id, external_user_id=conversation.route_external_user_id,
                )[:2]
            ]
        identity = identities[0] if len(identities) == 1 else None
        phone = None
        if identity and provider == IntegrationProvider.TELEGRAM and identity.phone_verified_at:
            verified = normalize_owner_phone(identity.owner_shared_phone)
            if verified and verified == normalize_owner_phone(contact.phone):
                phone = verified
        return Response({
            "organizationId": str(self._org(request).public_id),
            "conversationId": str(conversation.pk),
            "contactId": str(contact.pk),
            "channel": conversation.channel.code,
            "provider": provider,
            "providerContactReference": None,
            "displayName": safe_label(contact.name),
            "username": safe_label(identity.username) if identity else None,
            "phone": phone,
            "phoneProvenance": "telegram_sender_owned_share" if phone else "unknown",
        }, headers={"Cache-Control": "private, no-store"})
