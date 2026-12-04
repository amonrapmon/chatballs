from django.urls import path

from chatballs.identity.operator_oauth import management

urlpatterns = [
    path("", management.clients, name="operator-oauth-admin-list"),
    path("<uuid:client_id>/", management.update_client, name="operator-oauth-admin-config"),
    path("<uuid:client_id>/rotate/", management.rotate, name="operator-oauth-admin-rotate"),
    path("<uuid:client_id>/grants/", management.grants, name="operator-oauth-admin-grants"),
    path("<uuid:client_id>/grants/<int:grant_id>/revoke/", management.revoke, name="operator-oauth-admin-revoke"),
]
