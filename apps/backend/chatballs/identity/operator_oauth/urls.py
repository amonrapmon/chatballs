from django.urls import path

from chatballs.identity.operator_oauth import views

urlpatterns = [
    path("<uuid:organization_id>/authorize/", views.authorize, name="operator-oauth-authorize"),
    path("<uuid:organization_id>/configuration/", views.configuration, name="operator-oauth-configuration"),
    path("<uuid:organization_id>/token/", views.exchange, name="operator-oauth-token"),
    path("<uuid:organization_id>/revoke/", views.revoke_token, name="operator-oauth-revoke"),
    path("<uuid:organization_id>/connections/", views.permissions, name="operator-oauth-connections"),
]
