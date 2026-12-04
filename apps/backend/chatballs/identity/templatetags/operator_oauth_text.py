from django import template

from chatballs.i18n import t

register = template.Library()


@register.simple_tag
def operator_text(key):
    return t(key)


@register.filter
def operator_scope(scope):
    return t({
        "conversations:read": "identity.operator_oauth_read",
        "conversations:realtime": "identity.operator_oauth_realtime",
        "messages:send": "identity.operator_oauth_send",
    }[scope])
