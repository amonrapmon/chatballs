from django.db.models import F, Q
from django.utils import timezone

from chatballs.identity.operator_oauth.models import OperatorOAuthGrant
from chatballs.identity.operator_oauth.policy import grant_valid


def current_grants(organization_id, **filters):
    now = timezone.now()
    rows = (OperatorOAuthGrant.objects.select_related("client", "membership__user")
            .filter(organization_id=organization_id, revoked=False, client__enabled=True,
                    client_revision=F("client__revision"), token_digest__isnull=False, **filters)
            .filter(Q(idle_expires_at__gt=now, authorization_expires_at__gt=now)
                    | Q(authorization_expires_at__isnull=True, token_expires_at__gt=now, security_stamp="")
                    | (Q(idle_expires_at__gt=now) & ~Q(security_stamp="")))
            .order_by("-authorized_at", "-pk"))
    # Bound per-request credential-state queries; no unbounded scan of operator sessions.
    return [grant for grant in rows[:100] if grant_valid(grant)]
