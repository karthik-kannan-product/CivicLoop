import json
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST
from evaluations.judge import run_fixed_judge
from identity.exceptions import IdentityRateLimited, IdentityUnavailable
from identity.rate_limits import check_customer_demo_limit
from identity.request_context import source_ip
from identity.services.authentication import logout_administrator

from .models import ApprovalRequest, CustomerDemo, DemoActor, Workflow
from .pilot import (
    list_eventbrite_events,
    owner_operator,
    refresh_configured_eventbrite_events,
    select_eventbrite_event,
    start_manual_event,
    update_event_facts,
)
from .services import (
    DEMO_USERS,
    DemoError,
    actor_for_user,
    answer_questions,
    current_workflow,
    decide_approval,
    reset_demo,
    run_workflow,
    seed_demo_users,
    seed_sample_workflow,
    serialize_demo,
    submit_workflow,
    workflow_for,
)


def _customer(request: HttpRequest) -> CustomerDemo | None:
    return getattr(request.user, "customerdemo", None)


def _scoped_workflow(request: HttpRequest, workflow_id: UUID) -> Workflow:
    customer = _customer(request)
    if (
        customer.workflow_id != workflow_id
        if customer
        else CustomerDemo.objects.filter(workflow_id=workflow_id).exists()
    ):
        raise DemoError("workflow_not_found", "The workflow does not exist.", 404)
    return workflow_for(workflow_id)


def _customer_rate(request: HttpRequest, operation: str) -> None:
    try:
        check_customer_demo_limit(operation=operation, source_ip=source_ip(request))
    except IdentityRateLimited:
        raise DemoError("try_later", "Too many attempts. Try again in 15 minutes.", 429) from None
    except IdentityUnavailable:
        raise DemoError("sign_in_unavailable", "Try again in a moment.", 503) from None


def _body(request: HttpRequest) -> dict[str, Any]:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    try:
        if len(request.body) > 16384:
            raise ValueError
        parsed = json.loads(request.body or b"{}", object_pairs_hook=unique)
    except ValueError:
        raise DemoError("invalid_json", "Request body must be valid JSON.") from None
    if not isinstance(parsed, dict):
        raise DemoError("invalid_json", "Request body must be a JSON object.")
    return parsed


def _actor(request: HttpRequest) -> DemoActor:
    administrator = getattr(request, "administrator_session", None)
    if administrator is not None and not administrator.recovery_restricted:
        return owner_operator(administrator)
    if not request.user.is_authenticated:
        raise DemoError("authentication_required", "Sign in to use the demo workspace.", 401)
    return actor_for_user(request.user)


def _operator(request: HttpRequest) -> DemoActor:
    actor = _actor(request)
    if actor.role != DemoActor.Role.OPERATOR:
        raise DemoError("operator_required", "Only the operator can reset the demo workspace.", 403)
    return actor


def _problem(request: HttpRequest, error: DemoError) -> JsonResponse:
    title = error.code.replace("_", " ").capitalize()

    payload = {
        "type": f"urn:civicloop:problem:{error.code}",
        "title": title,
        "status": error.status,
        "detail": error.message,
        "instance": request.path,
        "code": error.code,
        "message": error.message,
    }
    return JsonResponse(
        payload,
        status=error.status,
        content_type="application/problem+json",
    )


def _respond(
    request: HttpRequest,
    operation: Callable[[], dict[str, Any]],
) -> JsonResponse:
    try:
        return JsonResponse(operation())
    except DemoError as error:
        return _problem(request, error)


def _session_payload(
    actor: DemoActor, *, administrator: bool = False, customer_demo: bool = False
) -> dict[str, Any]:
    return {
        "user": {
            "username": actor.user.username,
            "display_name": actor.display_name,
            "role": actor.role,
            "administrator": administrator,
            **({"customer_demo": True} if customer_demo else {}),
            **(
                {
                    "hermes_enabled": bool(
                        settings.CIVICLOOP_HERMES_ENABLED
                        and settings.CIVICLOOP_HERMES_PENDING_OPERATIONS_ENABLED
                    )
                }
                if administrator
                else {}
            ),
        }
    }


@ensure_csrf_cookie
@require_GET
def auth_session(request: HttpRequest) -> JsonResponse:
    return _respond(
        request,
        lambda: _session_payload(
            _actor(request),
            administrator=getattr(request, "administrator_session", None) is not None,
            customer_demo=_customer(request) is not None,
        ),
    )


@ensure_csrf_cookie
@require_GET
def customer_registration_session(_request: HttpRequest) -> JsonResponse:
    return JsonResponse({"ready": True}, headers={"Cache-Control": "no-store"})


@require_POST
@sensitive_variables()
def customer_register(request: HttpRequest) -> JsonResponse:
    @sensitive_variables()
    @transaction.atomic
    def operation() -> dict[str, Any]:
        if request.user.is_authenticated:
            raise DemoError("already_signed_in", "Sign out before creating an account.", 409)
        _customer_rate(request, "register")
        body = _body(request)
        if set(body) != {"username", "email", "password"} or not all(
            isinstance(value, str) for value in body.values()
        ):
            raise DemoError(
                "invalid_registration", "Enter a username, email address, and password."
            )
        username = body["username"].strip().lower()
        email = body["email"].strip()
        password = body["password"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,39}", username):
            raise DemoError(
                "invalid_username", "Use 3–40 letters, numbers, periods, underscores, or hyphens."
            )
        if len(email) > 254:
            raise DemoError("invalid_email", "Enter a valid email address.")
        try:
            validate_email(email)
        except ValidationError:
            raise DemoError("invalid_email", "Enter a valid email address.") from None
        if not 12 <= len(password) <= 128:
            raise DemoError("invalid_password", "Use a password between 12 and 128 characters.")
        user = User(username=username, email=email)
        try:
            validate_password(password, user)
        except ValidationError as error:
            raise DemoError("invalid_password", " ".join(error.messages)) from None
        if User.objects.filter(username__iexact=username).exists() or username in DEMO_USERS:
            raise DemoError("username_unavailable", "That username is unavailable.", 409)
        user.set_password(password)
        user, created = User.objects.get_or_create(
            username=username, defaults={"email": email, "password": user.password}
        )
        if not created:
            raise DemoError("username_unavailable", "That username is unavailable.", 409)
        prefix = f"customer-{uuid4().hex}"
        operator = DemoActor.objects.create(
            slug=f"{prefix}-op", display_name="Maya Chen", role=DemoActor.Role.OPERATOR, user=user
        )
        reviewer = DemoActor.objects.create(
            slug=f"{prefix}-review", display_name="Jordan Brooks", role=DemoActor.Role.APPROVER
        )
        workflow = seed_sample_workflow(operator, prefix, "customer_demo_requested")
        CustomerDemo.objects.create(user=user, workflow=workflow, reviewer=reviewer)
        return {"registered": True}

    response = _respond(request, operation)
    if response.status_code == 200:
        response.status_code = 201
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@sensitive_variables()
def auth_login(request: HttpRequest) -> JsonResponse:
    @sensitive_variables()
    def operation() -> dict[str, Any]:
        body = _body(request)
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        if username in DEMO_USERS:
            seed_demo_users()
        else:
            _customer_rate(request, "login")
        if len(username) > 150 or len(password) > 128:
            raise DemoError("invalid_credentials", "Check your username and password.", 401)
        user = authenticate(request, username=username, password=password)
        if user is None:
            raise DemoError("invalid_credentials", "Check your username and password.", 401)
        if username in DEMO_USERS and not DemoActor.objects.filter(user=user).exists():
            reset_demo()
        try:
            actor = actor_for_user(user)
        except DemoError:
            raise DemoError(
                "invalid_credentials", "Check your username and password.", 401
            ) from None
        customer = CustomerDemo.objects.filter(user=user).exists()
        django_login(request, user)
        return _session_payload(actor, customer_demo=customer)

    return _respond(request, operation)


@require_POST
def auth_logout(request: HttpRequest) -> JsonResponse:
    if getattr(request, "administrator_session", None) is not None:
        logout_administrator(request)
        return JsonResponse({"logged_out": True})
    django_logout(request)
    return JsonResponse({"logged_out": True})


@require_GET
def demo_state(request: HttpRequest) -> JsonResponse:
    def operation() -> dict[str, Any]:
        actor = _actor(request)
        customer = _customer(request)
        if customer:
            return serialize_demo(customer.workflow)
        administrator = getattr(request, "administrator_session", None)
        if administrator is None or administrator.recovery_restricted:
            return serialize_demo()

        owned = Workflow.objects.filter(revision__author=actor)
        selected_id = request.session.get("launchloop_workflow_id")
        selected = owned.filter(pk=selected_id).first() if selected_id else None
        workflow = selected or owned.order_by("-updated_at", "-pk").first() or current_workflow()
        state = serialize_demo(workflow)
        run_id = (
            workflow.agent_runs.filter(
                hermes_lane=True,
                event_revision_id=state["event"]["revision"]["id"],
                package_hash=state["workflow"]["package_hash"] or "",
                hermes_binding__actor=actor,
                hermes_binding__owner_session__profile_id=administrator.profile_id,
            )
            .order_by("-created_at", "-pk")
            .values_list("id", flat=True)
            .first()
        )
        if run_id is not None:
            state["hermes_run_id"] = str(run_id)
        return state

    response = _respond(request, operation)
    response["Cache-Control"] = "no-store"
    return response


def _administrator(request: HttpRequest):
    administrator = getattr(request, "administrator_session", None)
    if administrator is None:
        raise DemoError("authentication_required", "Administrator sign-in is required.", 401)
    if administrator.recovery_restricted:
        raise DemoError("recovery_restricted", "Complete administrator recovery to continue.", 403)
    return administrator


def _pilot_error(error: ValueError) -> DemoError:
    code = str(error)
    if code == "event_not_found":
        status = 404
    elif code in {"event_unavailable", "review_in_progress", "eventbrite_not_configured"}:
        status = 409
    elif code.startswith("eventbrite_"):
        status = 503
    else:
        status = 400
    return DemoError(code, code.replace("_", " ").capitalize() + ".", status)


@require_GET
def eventbrite_events(request: HttpRequest) -> JsonResponse:
    return _respond(
        request,
        lambda: (
            _administrator(request),
            {
                "events": list_eventbrite_events(),
                "next_cursor": None,
                "has_more": False,
                "complete": False,
            },
        )[1],
    )


@require_POST
def eventbrite_events_refresh(request: HttpRequest) -> JsonResponse:
    def operation() -> dict[str, Any]:
        allowed = {
            "cursor",
            "page_size",
            "status",
            "changed_since",
            "changed_until",
            "created_since",
            "created_until",
        }
        if set(request.GET) - allowed or any(
            len(request.GET.getlist(key)) != 1 for key in request.GET
        ):
            raise DemoError("invalid_eventbrite_query", "Use supported draft browsing filters.")
        filters: dict[str, Any] = {}
        for key in allowed - {"cursor", "status", "page_size"}:
            if key in request.GET:
                filters[key] = request.GET[key]
        if "status" in request.GET:
            filters["statuses"] = tuple(request.GET["status"].split(","))
        if "page_size" in request.GET:
            try:
                filters["page_size"] = int(request.GET["page_size"])
            except ValueError:
                raise DemoError(
                    "invalid_eventbrite_query", "Choose a page size from 1 to 20."
                ) from None
        try:
            result = refresh_configured_eventbrite_events(
                administrator=_administrator(request),
                cursor=request.GET.get("cursor"),
                **filters,
            )
        except ValueError as error:
            raise _pilot_error(error) from None
        return result

    return _respond(request, operation)


@require_POST
def eventbrite_event_select(request: HttpRequest, source_id: UUID) -> JsonResponse:
    def operation() -> dict[str, Any]:
        actor = owner_operator(_administrator(request))
        try:
            workflow = select_eventbrite_event(source_id, actor)
        except ValueError as error:
            raise _pilot_error(error) from None
        request.session["launchloop_workflow_id"] = str(workflow.id)
        return serialize_demo(workflow)

    return _respond(request, operation)


@require_POST
def manual_event_start(request: HttpRequest) -> JsonResponse:
    def operation() -> dict[str, Any]:
        try:
            actor = owner_operator(_administrator(request))
            workflow = start_manual_event(_body(request), actor)
        except ValueError as error:
            raise _pilot_error(error) from None
        request.session["launchloop_workflow_id"] = str(workflow.id)
        return serialize_demo(workflow)

    return _respond(request, operation)


@require_POST
def workflow_facts(request: HttpRequest, workflow_id: UUID) -> JsonResponse:
    def operation():
        actor = owner_operator(_administrator(request))
        _scoped_workflow(request, workflow_id)
        try:
            workflow = update_event_facts(workflow_id, _body(request), actor)
        except ValueError as error:
            raise _pilot_error(error) from None
        return serialize_demo(workflow)

    return _respond(request, operation)


@require_POST
def demo_reset(request: HttpRequest) -> JsonResponse:
    def operation() -> dict[str, Any]:
        if _customer(request) or getattr(request, "administrator_session", None) is not None:
            raise DemoError("demo_only", "Production administrators cannot reset live work.", 403)
        _operator(request)
        return serialize_demo(reset_demo())

    return _respond(request, operation)


@require_POST
def workflow_run(request: HttpRequest, workflow_id: UUID) -> JsonResponse:
    from .owner_events import source_kind

    def operation():
        _actor(request)
        if source_kind(_scoped_workflow(request, workflow_id).revision) != "synthetic":
            return _owner_run(request, workflow_id)
        return serialize_demo(run_workflow(workflow_id, _actor(request)))

    return _respond(request, operation)


def _owner_run(request, workflow_id):
    actor = owner_operator(_administrator(request))
    if workflow_for(workflow_id).revision.author_id != actor.pk:
        raise DemoError("event_owner_required", "Only the event owner can prepare it.", 403)
    try:
        return serialize_demo(run_workflow(workflow_id, actor))
    except ValueError:
        raise DemoError("invalid_event_facts", "Check the public event facts.", 400) from None


@require_POST
def workflow_evaluate(request: HttpRequest, workflow_id: UUID) -> JsonResponse:
    def operation() -> dict[str, Any]:
        administrator = _administrator(request)
        workflow = _scoped_workflow(request, workflow_id)
        try:
            run_fixed_judge(workflow, administrator)
        except ValueError as error:
            raise DemoError(
                str(error),
                "A review-ready package is required before evaluation.",
                409,
            ) from None
        return serialize_demo(workflow)

    return _respond(request, operation)


@require_POST
def workflow_answers(request: HttpRequest, workflow_id: UUID) -> JsonResponse:
    def operation() -> dict[str, Any]:
        actor = _actor(request)
        _scoped_workflow(request, workflow_id)
        return serialize_demo(answer_questions(workflow_id, actor, _body(request)))

    return _respond(request, operation)


@require_POST
def workflow_submit(request: HttpRequest, workflow_id: UUID) -> JsonResponse:
    def operation() -> dict[str, Any]:
        actor = _actor(request)
        workflow = _scoped_workflow(request, workflow_id)
        submit_workflow(workflow_id, actor)
        return serialize_demo(workflow)

    return _respond(request, operation)


@require_POST
def approval_decision(request: HttpRequest, approval_id: UUID) -> JsonResponse:
    def operation() -> dict[str, Any]:
        actor = _actor(request)
        workflow_id = (
            ApprovalRequest.objects.filter(pk=approval_id)
            .values_list("workflow_id", flat=True)
            .first()
        )
        if workflow_id is None:
            raise DemoError("approval_not_found", "The approval request does not exist.", 404)
        _scoped_workflow(request, workflow_id)
        customer = _customer(request)
        if customer and request.headers.get("X-Demo-Actor") == "jordan":
            actor = customer.reviewer
        body = _body(request)
        approval = decide_approval(
            approval_id,
            actor,
            str(body.get("decision", "")),
            str(body.get("package_hash", "")),
            str(body.get("reason", "")),
        )
        return serialize_demo(approval.workflow)

    return _respond(request, operation)
