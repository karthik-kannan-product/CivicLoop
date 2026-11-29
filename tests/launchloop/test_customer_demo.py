import pytest
from django.contrib.auth.models import User
from django.test import Client
from launchloop.models import CustomerDemo

PASSWORD = "c0pper-ridge-zinc-81"


def post(client, path, data=None, **headers):
    return client.post(path, data or {}, content_type="application/json", **headers)


def register(client, username):
    assert client.get("/api/v1/auth/registration").status_code == 200
    return post(
        client,
        "/api/v1/auth/register",
        {"username": username, "email": f"{username}@example.test", "password": PASSWORD},
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )


def login(client, username):
    return post(
        client,
        "/api/v1/auth/login",
        {"username": username, "password": PASSWORD},
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )


@pytest.mark.django_db
def test_customer_registers_requests_signs_in_and_completes_a_private_sample(settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.CIVICLOOP_ADMIN_IDENTITY_ENABLED = True
    settings.CIVICLOOP_INTEGRATIONS_ENABLED = True
    customer = Client(enforce_csrf_checks=True)
    outsider = Client(enforce_csrf_checks=True)
    assert post(customer, "/api/v1/auth/register").status_code == 403
    assert register(customer, "demo-first").status_code == 201
    assert register(customer, "demo-first").status_code == 409
    assert CustomerDemo.objects.count() == 1
    assert customer.get("/api/v1/demo").status_code == 401
    assert User.objects.get(username="demo-first").check_password(PASSWORD)
    assert register(outsider, "demo-second").status_code == 201
    signed_in = login(customer, "demo-first").json()["user"]
    assert signed_in["customer_demo"] is True
    assert signed_in["administrator"] is False
    assert login(outsider, "demo-second").status_code == 200
    state = customer.get("/api/v1/demo").json()
    other = outsider.get("/api/v1/demo").json()
    assert state["workflow"]["id"] != other["workflow"]["id"]
    assert {actor["slug"] for actor in state["actors"]} == {"maya", "jordan"}
    other_workflow = other["workflow"]["id"]
    workflow = state["workflow"]["id"]

    def acting_post(suffix, data=None, **headers):
        return post(
            customer,
            f"/api/v1/workflows/{workflow}/{suffix}",
            data,
            HTTP_X_CSRFTOKEN=customer.cookies["csrftoken"].value,
            **headers,
        )

    assert (
        post(
            customer,
            f"/api/v1/workflows/{other_workflow}/runs",
            HTTP_X_CSRFTOKEN=customer.cookies["csrftoken"].value,
        ).status_code
        == 404
    )
    assert customer.get("/api/v1/eventbrite/events").status_code == 401
    assert acting_post("runs").json()["workflow"]["status"] == "needs_input"
    assert (
        acting_post(
            "answers",
            {
                "venue_name": "Example Community Room",
                "venue_address": "100 Example Street",
                "access_instructions": "Use the east entrance.",
            },
        ).json()["workflow"]["status"]
        == "draft"
    )
    assert acting_post("runs").json()["workflow"]["status"] == "ready_for_review"
    approval = acting_post("submit").json()["approval"]
    decision_path = f"/api/v1/approvals/{approval['id']}/decision"
    decision = {"decision": "approve", "package_hash": approval["package_hash"]}
    assert (
        post(
            outsider,
            decision_path,
            decision,
            HTTP_X_DEMO_ACTOR="jordan",
            HTTP_X_CSRFTOKEN=outsider.cookies["csrftoken"].value,
        ).status_code
        == 404
    )
    assert (
        post(
            customer,
            decision_path,
            decision,
            HTTP_X_DEMO_ACTOR="maya",
            HTTP_X_CSRFTOKEN=customer.cookies["csrftoken"].value,
        ).status_code
        == 403
    )
    result = post(
        customer,
        decision_path,
        decision,
        HTTP_X_DEMO_ACTOR="jordan",
        HTTP_X_CSRFTOKEN=customer.cookies["csrftoken"].value,
    ).json()
    assert result["workflow"]["status"] == "completed"
    assert result["execution"]["receipt"]["mode"] == "simulation"
    assert outsider.get("/api/v1/demo").json()["workflow"]["status"] == "draft"
    assert (
        post(
            customer,
            "/api/v1/auth/logout",
            HTTP_X_CSRFTOKEN=customer.cookies["csrftoken"].value,
        ).status_code
        == 200
    )
    assert customer.get("/api/v1/demo").status_code == 401
    assert login(customer, "demo-first").status_code == 200
    assert customer.get("/api/v1/demo").json()["workflow"]["status"] == "completed"
