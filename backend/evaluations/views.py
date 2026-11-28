import hashlib
import json
import uuid

from agents.views import _owner_authorized, _problem
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from observability.links import phoenix_url

from evaluations.guardrails import MAX_ACTIVE_RULES, active_rules
from evaluations.models import EvaluationAttempt, EvaluationCaseVersion, GuardrailDecision
from evaluations.workspace import available_models, run_attempt

CASE_FIELDS = {"title": 120, "prompt": 1500, "required_text": 120, "forbidden_text": 120}


def _json(data, status=200):
    return JsonResponse(data, status=status, headers={"Cache-Control": "no-store"})


def _invalid(request, code="evaluation_input_invalid", status=400):
    detail = {
        "evaluation_input_invalid": "Check the synthetic case or candidate and try again.",
        "evaluation_case_missing": "The evaluation case version does not exist.",
        "evaluation_conflict": "Reload before retrying. The case version or run request changed.",
        "guardrail_evidence_invalid": "Select a failed attempt that found the excluded text.",
        "guardrail_limit": "Disable an active Hermes guardrail before enabling another.",
    }[code]
    return _problem(request, status, code, "Evaluation workspace", detail)


@sensitive_variables("raw", "value")
def _body(request):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError
        return data

    raw = request.body
    if len(raw) > 8192:
        raise ValueError
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if type(value) is not dict:
        raise ValueError
    return value


def _case_data(case):
    return {
        "id": str(case.id),
        "case_id": str(case.case_id),
        "revision": case.revision,
        **{key: getattr(case, key) for key in CASE_FIELDS},
    }


def _attempt_data(attempt):
    profile = attempt.model_profile
    return {
        "id": str(attempt.id),
        "status": attempt.status,
        "model": profile.model if profile else None,
        "profile": f"{profile.profile_id} r{profile.revision}" if profile else None,
        "required_found": attempt.required_found,
        "forbidden_found": attempt.forbidden_found,
        "output_digest": attempt.output_digest or None,
        "latency_ms": attempt.latency_ms,
        "input_tokens": attempt.input_tokens,
        "output_tokens": attempt.output_tokens,
        "cost_microusd": attempt.cost_microusd,
        "trace_id": attempt.trace_id or None,
        "created_at": attempt.created_at.isoformat(),
    }


def _decision_data(decision):
    return {
        "id": decision.pk,
        "enabled": decision.enabled,
        "revision": decision.case.revision,
        "forbidden_text": decision.case.forbidden_text,
        "attempt_id": str(decision.evidence_id),
        "created_at": decision.created_at.isoformat(),
    }


@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
@sensitive_variables("body", "values")
def cases(request):
    if (denied := _owner_authorized(request)) is not None:
        return denied
    owned = EvaluationCaseVersion.objects.filter(owner=request.user)
    if request.method == "GET":
        return _json(
            {
                "cases": [_case_data(case) for case in owned.order_by("-created_at", "-id")[:50]],
                "phoenix_url": phoenix_url(),
                "models": [
                    {
                        "id": profile.pk,
                        "model": profile.model,
                        "profile": profile.profile_id,
                        "revision": profile.revision,
                    }
                    for profile in available_models()[:40]
                ],
            }
        )
    try:
        body = _body(request)
        if set(body) != {*CASE_FIELDS, "parent", "synthetic"} or body["synthetic"] is not True:
            raise ValueError
        values = {}
        for key, limit in CASE_FIELDS.items():
            value = body[key]
            if type(value) is not str or len(value) > limit or "\x00" in value:
                raise ValueError
            values[key] = value.strip()
        if len(values["prompt"].encode("utf-8")) > CASE_FIELDS["prompt"]:
            raise ValueError
        if (
            not values["title"]
            or not values["prompt"]
            or not (values["required_text"] or values["forbidden_text"])
        ):
            raise ValueError
        parent_id = uuid.UUID(body["parent"]) if body["parent"] is not None else None
    except ValueError, TypeError, AttributeError:
        return _invalid(request)

    with transaction.atomic():
        if parent_id is None:
            return _json(_case_data(owned.create(owner=request.user, **values)), status=201)
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        parent = owned.filter(id=parent_id).first()
        if parent is None:
            return _invalid(request, "evaluation_case_missing", 404)
        if owned.filter(case_id=parent.case_id, revision__gt=parent.revision).exists():
            return _invalid(request, "evaluation_conflict", 409)
        return _json(
            _case_data(
                owned.create(
                    owner=request.user,
                    case_id=parent.case_id,
                    revision=parent.revision + 1,
                    **values,
                )
            ),
            status=201,
        )


@require_GET
def attempts(request, case_version):
    if (denied := _owner_authorized(request)) is not None:
        return denied
    case = EvaluationCaseVersion.objects.filter(owner=request.user, pk=case_version).first()
    if case is None:
        return _invalid(request, "evaluation_case_missing", 404)
    history = case.attempts.select_related("model_profile").order_by("-created_at", "-id")[:30]
    decisions = GuardrailDecision.objects.filter(
        case__owner=request.user, case__case_id=case.case_id
    ).select_related("case").order_by("-pk")[:20]
    return _json({
        "attempts": [_attempt_data(attempt) for attempt in history],
        "decisions": [_decision_data(decision) for decision in decisions],
    })


@require_POST
@sensitive_post_parameters()
@transaction.atomic
def guardrail(request, case_version):
    if (denied := _owner_authorized(request)) is not None:
        return denied
    try:
        body = _body(request)
        if set(body) != {"enabled", "attempt_id", "previous_id"}:
            raise ValueError
        enabled = body["enabled"]
        previous = body["previous_id"]
        if type(enabled) is not bool or (previous is not None and type(previous) is not int):
            raise ValueError
        attempt_id = uuid.UUID(body["attempt_id"]) if enabled else None
        if not enabled and body["attempt_id"] is not None:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return _invalid(request)
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    owned = EvaluationCaseVersion.objects.filter(owner=request.user)
    case = owned.filter(pk=case_version).first()
    if case is None:
        return _invalid(request, "evaluation_case_missing", 404)
    family = owned.filter(case_id=case.case_id)
    latest = GuardrailDecision.objects.filter(case__in=family).order_by("-pk").first()
    if previous != (latest.pk if latest else None):
        return _invalid(request, "evaluation_conflict", 409)
    if enabled:
        if family.filter(revision__gt=case.revision).exists():
            return _invalid(request, "evaluation_conflict", 409)
        evidence = case.attempts.filter(
            pk=attempt_id, status=EvaluationAttempt.Status.FAILED, forbidden_found=True
        ).first()
        if evidence is None or not case.forbidden_text:
            return _invalid(request, "guardrail_evidence_invalid")
        if latest and latest.enabled and latest.evidence_id == evidence.pk:
            return _json(_decision_data(latest))
        if (latest is None or not latest.enabled) and (
            active_rules(request.user.pk).count() >= MAX_ACTIVE_RULES
        ):
            return _invalid(request, "guardrail_limit", 409)
    else:
        if latest is None or not latest.enabled:
            return _invalid(request, "evaluation_conflict", 409)
        case, evidence = latest.case, latest.evidence
    decision = GuardrailDecision.objects.create(
        case=case,
        evidence=evidence,
        enabled=enabled,
        approval_session=request.administrator_session,
    )
    return _json(_decision_data(decision), 201)


@transaction.non_atomic_requests
@require_POST
@sensitive_post_parameters()
@sensitive_variables("body", "sample")
def create_attempt(request, case_version):
    if (denied := _owner_authorized(request)) is not None:
        return denied
    case = EvaluationCaseVersion.objects.filter(owner=request.user, pk=case_version).first()
    if case is None:
        return _invalid(request, "evaluation_case_missing", 404)
    try:
        body = _body(request)
        if set(body) != {"request_id", "profile_id", "sample_output"}:
            raise ValueError
        attempt_id = uuid.UUID(body["request_id"])
        profile_id, sample = body["profile_id"], body["sample_output"]
        if profile_id is None:
            if type(sample) is not str or not sample.strip() or len(sample.encode("utf-8")) > 4000:
                raise ValueError
        elif type(profile_id) is not int or profile_id < 1 or sample is not None:
            raise ValueError
    except TypeError, ValueError, AttributeError:
        return _invalid(request)
    fingerprint = hashlib.sha256(
        json.dumps([str(case.id), profile_id, sample]).encode()
    ).hexdigest()
    attempt = case.attempts.select_related("model_profile").filter(pk=attempt_id).first()
    if attempt is not None:
        if attempt.request_digest != fingerprint:
            return _invalid(request, "evaluation_conflict", 409)
        return _json(_attempt_data(attempt))
    profile = available_models().filter(pk=profile_id).first() if profile_id is not None else None
    if profile_id is not None and profile is None:
        return _invalid(request)
    # The unique request ID is committed before calling the provider. An uncertain
    # HTTP outcome can be checked using the same ID without a second model call.
    attempt, created = EvaluationAttempt.objects.get_or_create(
        pk=attempt_id,
        defaults={"case": case, "model_profile": profile, "request_digest": fingerprint},
    )
    if attempt.case_id != case.id or attempt.request_digest != fingerprint:
        return _invalid(request, "evaluation_conflict", 409)
    if created:
        run_attempt(attempt, request.administrator_session, sample)
    return _json(_attempt_data(attempt), status=201 if created else 200)
