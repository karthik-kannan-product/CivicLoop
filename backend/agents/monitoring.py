import re
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import (
    Case,
    Count,
    DurationField,
    ExpressionWrapper,
    F,
    IntegerField,
    Sum,
    When,
)
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from evaluations.models import EvaluationAttempt

from agents.models import AgentRun
from agents.views import _owner_authorized, _problem

TRACE_ID = re.compile(r"[a-f0-9]{32}")


def _milliseconds(value):
    if value is None:
        return None
    return round(value.total_seconds() * 1000 if isinstance(value, timedelta) else value)


def _report(query, latency, timestamps):
    buckets = timestamps.copy()
    outcomes = {}
    tokens = cost = count = 0
    duration_total = 0
    measured = 0
    for row in (
        query.annotate(day=TruncDate("created_at", tzinfo=UTC))
        .values("day", "status")
        .annotate(
            count=Count("id"),
            input_total=Sum("input_tokens"),
            output_total=Sum("output_tokens"),
            cost_total=Sum("cost_microusd"),
            latency_total=Sum(latency),
            measured=Count(latency),
        )
        .order_by()
    ):
        count += row["count"]
        tokens += row["input_total"] + row["output_total"]
        cost += row["cost_total"]
        duration_total += _milliseconds(row["latency_total"]) or 0
        measured += row["measured"]
        outcomes[row["status"]] = outcomes.get(row["status"], 0) + row["count"]
        buckets[row["day"].isoformat()] += row["count"]
    return {
        "count": count,
        "tokens": tokens,
        "cost_microusd": cost,
        "mean_latency_ms": round(duration_total / measured) if measured else None,
        "outcomes": outcomes,
        "days": [{"date": day, "count": value} for day, value in buckets.items()],
    }


def _recent(query, kind, latency):
    rows = (
        query.annotate(measured_latency=latency)
        .values(
            "id",
            "created_at",
            "trace_id",
            "status",
            "model_profile__model",
            "measured_latency",
        )
        .order_by("-created_at", "-id")[:12]
    )
    return [
        {
            "id": str(row["id"]),
            "kind": kind,
            "created_at": row["created_at"].isoformat(),
            "status": row["status"],
            "model": row["model_profile__model"],
            "latency_ms": _milliseconds(row["measured_latency"]),
            "trace_id": row["trace_id"]
            if (TRACE_ID.fullmatch(row["trace_id"]) and row["trace_id"] != "0" * 32)
            else None,
        }
        for row in rows
    ]


def _phoenix_url():
    value = settings.CIVICLOOP_PHOENIX_URL
    try:
        target = urlsplit(value)
    except ValueError:
        return None
    if target.scheme != "https" or not target.hostname or target.username or target.password:
        return None
    return value if not target.query and not target.fragment else None


@require_GET
def owner_monitoring(request):
    if (denied := _owner_authorized(request)) is not None:
        return denied
    days = request.GET.get("days", "7")
    if days not in {"7", "14", "30"}:
        return _problem(
            request,
            400,
            "invalid_monitoring_window",
            "Invalid monitoring window",
            "Choose a 7, 14, or 30 day window.",
        )
    now = timezone.now()
    first = now.astimezone(UTC).date() - timedelta(days=int(days) - 1)
    start = datetime.combine(first, time.min, tzinfo=UTC)
    timestamps = {(first + timedelta(days=day)).isoformat(): 0 for day in range(int(days))}
    hermes = AgentRun.objects.filter(
        hermes_lane=True,
        hermes_binding__actor__user_id=request.user.pk,
        created_at__gte=start,
        created_at__lte=now,
    )
    evaluations = EvaluationAttempt.objects.filter(
        case__owner=request.user,
        created_at__gte=start,
        created_at__lte=now,
    )
    hermes_latency = ExpressionWrapper(
        F("finished_at") - F("started_at"), output_field=DurationField()
    )
    # A queued or interrupted attempt has no measured latency yet.
    evaluation_latency = Case(
        When(status=EvaluationAttempt.Status.RUNNING, then=None),
        default=F("latency_ms"),
        output_field=IntegerField(),
    )
    recent = _recent(hermes, "hermes", hermes_latency) + _recent(
        evaluations,
        "evaluation",
        evaluation_latency,
    )
    return JsonResponse(
        {
            "days": int(days),
            "as_of": now.isoformat(),
            "hermes": _report(hermes, hermes_latency, timestamps),
            "evaluations": _report(evaluations, evaluation_latency, timestamps),
            "recent": sorted(recent, key=lambda record: record["created_at"], reverse=True)[:12],
            "telemetry_enabled": settings.CIVICLOOP_TELEMETRY_ENABLED,
            "phoenix_url": _phoenix_url(),
        },
        headers={"Cache-Control": "no-store"},
    )
