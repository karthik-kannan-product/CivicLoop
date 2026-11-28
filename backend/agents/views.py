import json
import re
import uuid
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST
from evaluations.guardrails import bound_decision_ids
from identity.models import AdministratorSession
from launchloop.models import DemoActor, Workflow
from launchloop.pilot import owner_operator

from agents.models import (
    AgentRun,
    AgentRunControl,
    BudgetLedgerRecord,
    BudgetReservation,
    DraftOperation,
    MCPSubmission,
)


def _problem(request: HttpRequest, status: int, code: str, title: str, detail: str) -> JsonResponse:
    return JsonResponse(
        {
            "type": f"https://civicloop.karthikkannan.ca/problems/{code.replace('_', '-')}",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": request.path,
            "code": code,
            "message": detail,
        },
        status=status,
        content_type="application/problem+json",
        headers={"Cache-Control": "no-store"},
    )


def _authorized(request: HttpRequest) -> JsonResponse | None:
    metadata = getattr(request, "administrator_session", None)
    if isinstance(metadata, AdministratorSession) and not metadata.recovery_restricted:
        return None
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return _problem(
            request,
            401,
            "authentication_required",
            "Authentication required",
            "Owner or reviewer authentication is required.",
        )
    try:
        actor = user.launchloop_actor
    except DemoActor.DoesNotExist:
        actor = None
    if actor is None or actor.role != DemoActor.Role.APPROVER:
        return _problem(
            request,
            403,
            "reviewer_required",
            "Reviewer required",
            "Owner or authorized reviewer access is required.",
        )
    return None


def _run_or_problem(
    request: HttpRequest, run_id: uuid.UUID
) -> tuple[AgentRun | None, JsonResponse | None]:
    denied = _authorized(request)
    if denied is not None:
        return None, denied
    try:
        run = AgentRun.objects.select_related(
            "workflow",
            "event_revision",
            "routing_policy",
            "model_profile",
        ).get(pk=run_id)
    except AgentRun.DoesNotExist:
        return None, _problem(
            request,
            404,
            "agent_run_not_found",
            "Agent run not found",
            "The requested agent run does not exist.",
        )
    if run.hermes_lane:
        denied = _owner_authorized(request)
        if denied is not None:
            return None, denied
    return run, None


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _read_view(
    serializer: Callable[[AgentRun], dict[str, object]],
) -> Callable[[HttpRequest, uuid.UUID], JsonResponse]:
    @require_GET
    def view(request: HttpRequest, run_id: uuid.UUID) -> JsonResponse:
        run, error = _run_or_problem(request, run_id)
        if error is not None:
            return error
        assert run is not None
        return JsonResponse(serializer(run), headers={"Cache-Control": "no-store"})

    return view


def _run_payload(run: AgentRun) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "run_id": str(run.id),
        "workflow_id": str(run.workflow_id),
        "event_revision_id": run.event_revision_id,
        "package_hash": run.package_hash,
        "routing_policy": {
            "id": run.routing_policy.policy_id,
            "revision": run.routing_policy.revision,
        },
        "model_profile": {
            "id": run.model_profile.profile_id,
            "revision": run.model_profile.revision,
        },
        "privacy_mode": run.privacy_mode,
        "status": run.status,
        "attempt": run.attempt,
        "queued_at": run.queued_at.isoformat(),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "failure_category": run.failure_category or None,
        "trace": {"trace_id": run.trace_id, "span_count": run.span_count},
        "usage": {
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
            "cost_microusd": run.cost_microusd,
        },
    }


def _steps_payload(run: AgentRun) -> dict[str, object]:
    return {
        "run_id": str(run.id),
        "steps": [
            {
                "step_id": str(step.id),
                "sequence": step.sequence,
                "kind": step.kind,
                "status": step.status,
                "started_at": _iso(step.started_at),
                "finished_at": _iso(step.finished_at),
                "input_summary": step.input_summary or None,
                "output_summary": step.output_summary or None,
                "failure_category": step.failure_category or None,
                "telemetry": {
                    "duration_ms": step.duration_ms,
                    "input_tokens": step.input_tokens,
                    "output_tokens": step.output_tokens,
                },
            }
            for step in run.steps.all()[:1000]
        ],
    }


def _evaluations_payload(run: AgentRun) -> dict[str, object]:
    return {
        "run_id": str(run.id),
        "results": [
            {
                "result_id": str(result.id),
                "evaluator": result.evaluator,
                "outcome": result.outcome,
                "score": float(result.score) if result.score is not None else None,
                "reason_codes": result.reason_codes,
                "summary": result.summary,
                "created_at": result.created_at.isoformat(),
                "advisory_only": result.advisory_only,
            }
            for result in run.evaluation_results.order_by("created_at")[:100]
        ],
    }


def _usage_payload(run: AgentRun) -> dict[str, object]:
    reservation = BudgetReservation.objects.filter(run_id=run.id).first()
    records = BudgetLedgerRecord.objects.filter(run_id=run.id).order_by("recorded_at")[:4]
    return {
        "run_id": str(run.id),
        "reservation_status": reservation.status if reservation else None,
        "reserved_cost_microusd": reservation.reserved_cost_microusd if reservation else 0,
        "settled_cost_microusd": reservation.settled_cost_microusd if reservation else None,
        "ledger": [
            {
                "record_id": str(record.id),
                "entry_type": record.entry_type,
                "input_tokens": record.input_tokens,
                "output_tokens": record.output_tokens,
                "cost_microusd": record.cost_microusd,
                "recorded_at": record.recorded_at.isoformat(),
            }
            for record in records
        ],
    }


def _owner_authorized(request: HttpRequest) -> JsonResponse | None:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return _problem(
            request,
            401,
            "authentication_required",
            "Authentication required",
            "Owner authentication is required.",
        )
    metadata = getattr(request, "administrator_session", None)
    if not isinstance(metadata, AdministratorSession) or metadata.recovery_restricted:
        return _problem(
            request,
            403,
            "owner_required",
            "Owner required",
            "Full owner authentication is required.",
        )
    return None


def _hermes_run_or_problem(request: HttpRequest, run_id: uuid.UUID):
    denied = _owner_authorized(request)
    if denied is not None:
        return None, denied
    run = AgentRun.objects.filter(pk=run_id, hermes_lane=True).first()
    if run is None:
        return None, _problem(
            request,
            404,
            "agent_run_not_found",
            "Agent run not found",
            "The requested Hermes run does not exist.",
        )
    return run, None


@require_GET
def hermes_models(request: HttpRequest) -> JsonResponse:
    from integrations.exceptions import SecretUnavailable

    from agents.model_options import model_options, openai_catalog

    if (denied := _owner_authorized(request)) is not None:
        return denied
    data = {"models": model_options()}
    if request.GET.get("catalog") == "1":
        try:
            data["catalog"] = openai_catalog(request.administrator_session)
        except SecretUnavailable:
            return _problem(
                request, 503, "model_catalog_unavailable", "Model catalog unavailable",
                "The configured OpenAI connection could not list its models.",
            )
    return JsonResponse(data, headers={"Cache-Control": "no-store"})


def _accepted_operations(run: AgentRun):
    control = AgentRunControl.objects.filter(run=run).first()
    operations = DraftOperation.objects.none()
    if run.status == AgentRun.Status.SUCCEEDED and control and control.capability_id:
        operations = DraftOperation.objects.filter(
            proposal__capability_id=control.capability_id,
            proposal__kind="proposal",
            workflow_id=run.workflow_id,
            revision_id=run.event_revision_id,
            status="pending",
            approval__isnull=True,
            receipt__isnull=True,
        ).order_by("created_at", "id")
    return operations


def _hermes_status(run: AgentRun) -> dict[str, object]:
    control = AgentRunControl.objects.filter(run=run).first()
    proposals = 0
    if run.status == AgentRun.Status.SUCCEEDED and control and control.capability_id:
        proposals = min(
            20,
            MCPSubmission.objects.filter(
                capability_id=control.capability_id, kind="proposal"
            ).count(),
        )
    return {
        "schema_version": "1.0",
        "run_id": str(run.id),
        "status": run.status,
        "failure_category": run.failure_category or None,
        "cancel_requested": bool(control and control.cancel_requested_at),
        "proposal_count": proposals,
        "pending_operation_count": min(20, _accepted_operations(run).count()),
        "guardrail_decision_ids": bound_decision_ids(run.pk) or [],
    }


@require_GET
def run_detail(request: HttpRequest, run_id: uuid.UUID) -> JsonResponse:
    run, error = _run_or_problem(request, run_id)
    if error is not None:
        return error
    assert run is not None
    if run.hermes_lane:
        denied = _owner_authorized(request)
        if denied is not None:
            return denied
        payload = _hermes_status(run)
    else:
        payload = _run_payload(run)
    return JsonResponse(payload, headers={"Cache-Control": "no-store"})


def _small_body(request: HttpRequest, *, empty=False):
    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError
            result[name] = value
        return result

    length = int(request.META.get("CONTENT_LENGTH") or "0")
    if not 0 <= length <= 1024:
        raise ValueError
    raw = request.read(1025)
    if len(raw) > 1024:
        raise ValueError
    if empty and not raw:
        return {}
    if request.content_type != "application/json":
        raise ValueError
    return json.loads(raw, object_pairs_hook=unique_object)


@require_POST
@sensitive_post_parameters()
def start_hermes(request: HttpRequest, workflow_id: uuid.UUID) -> JsonResponse:
    from agents.tasks import HermesAdmissionDenied, HermesStartConflict, start_hermes_run

    denied = _owner_authorized(request)
    if denied is not None:
        return denied
    try:
        body = _small_body(request)
        key = uuid.UUID(request.headers.get("Idempotency-Key", ""))
        if str(key) != request.headers.get("Idempotency-Key", "").lower():
            raise ValueError
        if (
            type(body) is not dict
            or set(body) not in ({"revision_id"}, {"revision_id", "profile_id", "profile_revision"})
            or type(body["revision_id"]) is not int
            or body["revision_id"] <= 0
        ):
            raise ValueError
        model_selection = None
        if "profile_id" in body:
            profile_id, revision = body["profile_id"], body["profile_revision"]
            if (
                type(profile_id) is not str or not re.fullmatch(r"[a-z0-9_-]{1,64}", profile_id)
                or type(revision) is not int or not 1 <= revision <= 2**31 - 1
            ):
                raise ValueError
            model_selection = (profile_id, revision)
    except ValueError, TypeError, UnicodeError:
        return _problem(
            request,
            400,
            "invalid_request",
            "Invalid request",
            "A revision and UUID idempotency key are required.",
        )
    if not settings.CIVICLOOP_HERMES_ENABLED or not getattr(
        settings, "CIVICLOOP_HERMES_PENDING_OPERATIONS_ENABLED", False
    ):
        return _problem(
            request,
            503,
            "hermes_unavailable",
            "Hermes unavailable",
            "Hermes admission is disabled.",
        )
    if not Workflow.objects.filter(pk=workflow_id).exists():
        return _problem(
            request,
            404,
            "workflow_not_found",
            "Workflow not found",
            "The requested workflow does not exist.",
        )
    actor = owner_operator(request.administrator_session)
    try:
        run = start_hermes_run(
            idempotency_key=key,
            workflow_id=workflow_id,
            revision_id=body["revision_id"],
            actor_slug=actor.slug,
            owner_session_id=request.administrator_session.pk,
            **({"model_selection": model_selection} if model_selection is not None else {}),
        )
    except HermesStartConflict:
        return _problem(
            request,
            409,
            "idempotency_conflict",
            "Idempotency conflict",
            "This start key is bound to a different request.",
        )
    except HermesAdmissionDenied:
        return _problem(
            request,
            409,
            "hermes_admission_denied",
            "Hermes admission denied",
            "This workflow cannot start a Hermes run now.",
        )
    return JsonResponse(
        {"schema_version": "1.0", "run_id": str(run.id), "status": "queued"},
        status=202,
        headers={"Cache-Control": "no-store"},
    )


@require_GET
def pending_operations(request: HttpRequest, run_id: uuid.UUID) -> JsonResponse:
    run, error = _hermes_run_or_problem(request, run_id)
    if error is not None:
        return error
    assert run is not None
    return JsonResponse(
        {
            "schema_version": "1.0",
            "results": [
                {
                    "operation_id": str(item.id),
                    "provider": item.provider,
                    "operation_kind": item.operation_kind,
                    "status": "pending",
                    "action_digest": item.action_digest,
                }
                for item in _accepted_operations(run)[:20]
            ],
        },
        headers={"Cache-Control": "no-store"},
    )


@require_POST
@sensitive_post_parameters()
def cancel_hermes(request: HttpRequest, run_id: uuid.UUID) -> JsonResponse:
    from agents.tasks import cancel_hermes_run

    run, error = _hermes_run_or_problem(request, run_id)
    if error is not None:
        return error
    try:
        if _small_body(request, empty=True) != {}:
            raise ValueError
    except ValueError, TypeError, UnicodeError:
        return _problem(
            request,
            400,
            "invalid_request",
            "Invalid request",
            "Cancellation accepts an empty request.",
        )
    run = cancel_hermes_run(run_id)
    return JsonResponse(_hermes_status(run), status=202, headers={"Cache-Control": "no-store"})


run_steps = _read_view(_steps_payload)
run_evaluations = _read_view(_evaluations_payload)
run_usage = _read_view(_usage_payload)


@csrf_exempt
@sensitive_post_parameters()
def mcp_endpoint(request: HttpRequest) -> JsonResponse:
    """Stateless MCP JSON-RPC; only installed by the dedicated internal URLconf."""
    from agents.capabilities import AuthorizationDenied
    from agents.mcp import (
        authenticate_service,
        bind_call_metadata,
        bound_tool_context,
        dispatch_mcp_tool,
    )
    from agents.tool_schemas import (
        MAX_PAYLOAD_BYTES,
        TOOL_SCHEMAS,
        InvalidToolArguments,
        bounded_json,
    )

    def response(payload, status=200):
        return JsonResponse(payload, status=status, headers={"Cache-Control": "no-store"})

    rpc_id = None
    try:
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            raise AuthorizationDenied()
        identity = authorization[7:]
        authenticate_service(identity)
        request.get_host()
        if request.method != "POST":
            return response({"error": "Method not allowed."}, 405)
        # Service-to-service only; browsers cannot supply an accepted Origin.
        if request.headers.get("Origin"):
            raise AuthorizationDenied()
        if request.content_type != "application/json":
            raise InvalidToolArguments()
        length = int(request.META.get("CONTENT_LENGTH") or "0")
        if not 0 < length <= MAX_PAYLOAD_BYTES:
            raise InvalidToolArguments()
        raw = request.read(MAX_PAYLOAD_BYTES + 1)
        if len(raw) > MAX_PAYLOAD_BYTES:
            raise InvalidToolArguments()
        body = json.loads(raw)
        bounded_json(body)
        if (
            type(body) is not dict
            or set(body) - {"jsonrpc", "id", "method", "params"}
            or body.get("jsonrpc") != "2.0"
        ):
            raise InvalidToolArguments()
        rpc_id = body.get("id")
        if rpc_id is not None and not (
            (type(rpc_id) is int and 0 <= rpc_id <= 2**53)
            or (type(rpc_id) is str and 1 <= len(rpc_id) <= 128)
        ):
            raise InvalidToolArguments()
        method = body.get("method")
        params = body.get("params", {})
        if type(params) is not dict:
            raise InvalidToolArguments()
        if "_meta" in params:
            metadata = params["_meta"]
            if type(metadata) is not dict or set(metadata) - {"progressToken"}:
                raise InvalidToolArguments()
            if "progressToken" in metadata:
                progress_token = metadata["progressToken"]
                if not (
                    (type(progress_token) is int and 0 <= progress_token <= 2**53)
                    or (type(progress_token) is str and 1 <= len(progress_token) <= 128)
                ):
                    raise InvalidToolArguments()
            params = {key: value for key, value in params.items() if key != "_meta"}
        if method == "initialize":
            result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "civicloop", "version": "1.0"},
            }
        elif method == "notifications/initialized":
            return response({}, 202)
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            if params:
                raise InvalidToolArguments()
            capability = request.headers.get("X-CivicLoop-Capability", "")
            context, allowed = (
                bound_tool_context(capability) if capability else (None, TOOL_SCHEMAS.keys())
            )
            hidden = set(context or {})
            if context is not None:
                hidden.update({"request_id", "idempotency_key"})
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": name.replace("_", " "),
                        "inputSchema": {
                            **schema,
                            "properties": {
                                k: v for k, v in schema["properties"].items() if k not in hidden
                            },
                            "required": [k for k in schema["required"] if k not in hidden],
                        },
                    }
                    for name, schema in TOOL_SCHEMAS.items()
                    if name in allowed
                ]
            }
        elif method == "tools/call":
            if set(params) != {"name", "arguments"}:
                raise InvalidToolArguments()
            capability = request.headers.get("X-CivicLoop-Capability", "")
            context, _ = bound_tool_context(capability)
            arguments = params["arguments"]
            if context is not None:
                if type(arguments) is not dict:
                    raise InvalidToolArguments()
                if any(
                    k in arguments and (type(arguments[k]) is not type(v) or arguments[k] != v)
                    for k, v in context.items()
                ):
                    raise AuthorizationDenied()
                arguments = context | arguments
                arguments = bind_call_metadata(capability, params["name"], arguments)
            result_body = dispatch_mcp_tool(
                tool_name=params["name"],
                arguments=arguments,
                service_identity=identity,
                capability=capability,
            )
            result = {
                "content": [{"type": "text", "text": json.dumps(result_body)}],
                "structuredContent": result_body,
                "isError": False,
            }
        else:
            return response(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {"code": -32601, "message": "Method not found."},
                }
            )
        return response({"jsonrpc": "2.0", "id": rpc_id, "result": result})
    except AuthorizationDenied:
        from launchloop.models import AuditEvent

        AuditEvent.objects.create(
            action="mcp.transport_denied",
            target_type="mcp",
            target_id="broker",
            details={"reason": "authorization_failed"},
        )
        return response({"error": "Authorization failed."}, 401)
    except InvalidToolArguments, ValueError, TypeError, RecursionError, UnicodeError:
        return response(
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32602, "message": "Invalid tool arguments."},
            },
            400,
        )
    except Exception:
        # No exception detail, body, or authorization headers may enter logs or traces.
        return response(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {"code": -32603, "message": "Tool unavailable."},
            },
            503,
        )
