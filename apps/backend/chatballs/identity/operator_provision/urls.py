from django.urls import path

from chatballs.identity.operator_provision import browser, machine

urlpatterns = [
    path("requests/", machine.start, name="operator-provision-start"),
    path("requests/<uuid:request_id>/", browser.authorize, name="operator-provision-authorize"),
    path("redeem/", machine.redeem, name="operator-provision-redeem"),
    path("activate/", machine.activate, name="operator-provision-activate"),
]
