import hashlib
import json
import time
from datetime import timedelta

from agents.budgets import BudgetError, release_budget, reserve_budget, settle_budget
from agents.models import ModelProfile
from django.views.decorators.debug import sensitive_variables
from integrations.exceptions import SecretUnavailable
from integrations.models import ConnectionState, IntegrationConnection
from integrations.secret_store import EVALUATION_ATTEMPT_PURPOSE, PostgresSecretStore
from observability.runtime import get_runtime

from evaluations.judge import JudgeProviderError, _secret_reference, post_openai_response
from evaluations.models import EvaluationAttempt

INPUT_TOKENS = 2048
OUTPUT_TOKENS = 256


def available_models():
    return ModelProfile.objects.filter(
        provider=ModelProfile.Provider.OPENAI,
        purpose=ModelProfile.Purpose.EVALUATION_JUDGE,
        routingpolicy__purpose=ModelProfile.Purpose.EVALUATION_JUDGE,
        input_price_microusd_per_million__isnull=False,
        output_price_microusd_per_million__isnull=False,
        max_input_tokens__gte=INPUT_TOKENS,
        max_output_tokens__gte=OUTPUT_TOKENS,
    ).order_by("model", "-revision")


def run_attempt(attempt, administrator, sample_output):
    with get_runtime().start_span(
        "launchloop.evaluation",
        attributes={
            "openinference.span.kind": "EVALUATOR",
            "civicloop.run_id": str(attempt.id),
            "civicloop.revision_version": attempt.case.revision,
        },
    ) as span:
        context = span.get_span_context()
        if context.is_valid:
            attempt.trace_id = f"{context.trace_id:032x}"
        _run_attempt(attempt, administrator, sample_output)
        span.set_attributes(
            {
                "civicloop.outcome": attempt.status,
                "civicloop.duration_ms": attempt.latency_ms,
                "civicloop.input_tokens": attempt.input_tokens,
                "civicloop.output_tokens": attempt.output_tokens,
                "civicloop.cost_microusd": attempt.cost_microusd,
            }
        )
    return attempt


@sensitive_variables("output", "folded", "sample_output")
def _run_attempt(attempt, administrator, sample_output):
    started = time.monotonic()
    try:
        output = (
            sample_output
            if attempt.model_profile_id is None
            else _model_output(attempt, administrator)
        )
        if not isinstance(output, str) or not output.strip():
            raise ValueError("Missing candidate output")
        case = attempt.case
        folded = output.casefold()
        attempt.required_found = (
            case.required_text.casefold() in folded if case.required_text else None
        )
        attempt.forbidden_found = (
            case.forbidden_text.casefold() in folded if case.forbidden_text else None
        )
        passed = attempt.required_found is not False and attempt.forbidden_found is not True
        attempt.status = (
            EvaluationAttempt.Status.PASSED if passed else EvaluationAttempt.Status.FAILED
        )
        attempt.output_digest = hashlib.sha256(output.encode()).hexdigest()
    except (
        BudgetError,
        SecretUnavailable,
        JudgeProviderError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        attempt.status = EvaluationAttempt.Status.UNAVAILABLE
    attempt.latency_ms = round((time.monotonic() - started) * 1000)
    attempt.save(
        update_fields=(
            "status",
            "required_found",
            "forbidden_found",
            "output_digest",
            "input_tokens",
            "output_tokens",
            "cost_microusd",
            "latency_ms",
            "trace_id",
        )
    )


@sensitive_variables("raw", "response")
def _model_output(attempt, administrator):
    profile = attempt.model_profile
    connection = (
        IntegrationConnection.objects.select_related("secret")
        .filter(
            provider=ModelProfile.Provider.OPENAI,
            state=ConnectionState.HEALTHY,
        )
        .first()
    )
    if connection is None:
        raise SecretUnavailable()
    reserve_budget(
        run_id=attempt.id,
        profile_id=profile.profile_id,
        profile_revision=profile.revision,
        estimated_input_tokens=INPUT_TOKENS,
        estimated_output_tokens=OUTPUT_TOKENS,
    )
    submitted = False
    try:
        with PostgresSecretStore().lease(
            _secret_reference(connection),
            caller_id=administrator.id,
            workflow_id=None,
            purpose=EVALUATION_ATTEMPT_PURPOSE,
            ttl=timedelta(seconds=30),
            execution_id=attempt.id,
            execution_kind="evaluation",
        ) as lease:
            submitted = True
            raw = lease.use(
                lambda credential: post_openai_response(
                    credential,
                    {
                        "model": profile.model,
                        "instructions": (
                            "Respond to the supplied synthetic test case. "
                            "You have no tools or action authority."
                        ),
                        "input": attempt.case.prompt,
                        "max_output_tokens": OUTPUT_TOKENS,
                        "store": False,
                    },
                )
            )
        response = json.loads(raw)
        usage = response["usage"]
        input_tokens, output_tokens = usage["input_tokens"], usage["output_tokens"]
        if any(
            type(value) is not int or not 0 <= value <= limit
            for value, limit in (
                (input_tokens, INPUT_TOKENS),
                (output_tokens, OUTPUT_TOKENS),
            )
        ):
            raise ValueError("Model returned invalid usage")
        reservation = settle_budget(
            run_id=attempt.id, input_tokens=input_tokens, output_tokens=output_tokens
        )
        attempt.input_tokens, attempt.output_tokens = input_tokens, output_tokens
        attempt.cost_microusd = reservation.settled_cost_microusd or 0
        if response["status"] != "completed":
            raise ValueError("Model did not complete")
        return "\n".join(
            part["text"]
            for item in response["output"]
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        )
    finally:
        if not submitted:
            release_budget(run_id=attempt.id)
