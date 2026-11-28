from django.urls import path

from evaluations import views

urlpatterns = [
    path("evaluation-cases", views.cases, name="evaluation-cases"),
    path(
        "evaluation-cases/<uuid:case_version>/attempts", views.attempts, name="evaluation-attempts"
    ),
    path("evaluation-cases/<uuid:case_version>/run", views.create_attempt, name="evaluation-run"),
    path(
        "evaluation-cases/<uuid:case_version>/guardrail",
        views.guardrail,
        name="evaluation-guardrail",
    ),
]
