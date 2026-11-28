"""Enforce exact owner-approved exclusion checks on Hermes proposals."""

from django.db.models import OuterRef, Subquery

from evaluations.models import GuardrailDecision, GuardrailRunPolicy

MAX_ACTIVE_RULES = 16


def active_rules(owner_id):
    decisions = GuardrailDecision.objects.filter(case__owner_id=owner_id)
    latest = decisions.filter(case__case_id=OuterRef("case__case_id")).order_by("-pk")
    return decisions.filter(enabled=True, pk=Subquery(latest.values("pk")[:1])).select_related(
        "case"
    )


def bound_decision_ids(run_id):
    return (
        GuardrailRunPolicy.objects.filter(pk=run_id).values_list("decision_ids", flat=True).first()
    )


def blocking_rule(owner_id, proposal, *, run_id=None):
    if owner_id is None:
        return None
    bound_ids = bound_decision_ids(run_id) if run_id is not None else None
    if bound_ids == []:
        return None
    rules = (
        active_rules(owner_id)
        if bound_ids is None
        else GuardrailDecision.objects.filter(
            case__owner_id=owner_id, enabled=True, pk__in=bound_ids
        ).select_related("case")
    )
    content = [
        proposal["event_copy"],
        proposal["social"]["body"],
        proposal["invitation"]["subject"],
        proposal["invitation"]["body"],
        proposal["reminder"]["subject"],
        proposal["reminder"]["body"],
    ]
    folded = [item.casefold() for item in content]
    for rule in rules.order_by("pk"):
        term = rule.case.forbidden_text.casefold()
        if term and any(term in item for item in folded):
            return rule.pk
    return None
