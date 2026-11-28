import json
import re
from datetime import timedelta
from urllib.error import URLError
from urllib.request import Request, build_opener

from django.conf import settings
from evaluations.judge import _NoRedirects, _secret_reference
from integrations.exceptions import SecretUnavailable
from integrations.models import ConnectionState, IntegrationConnection
from integrations.secret_store import CONNECTION_TEST_PURPOSE, PostgresSecretStore

from agents.model_routes import parse_routes
from agents.models import ModelProfile


def configured_default():
    return (settings.CIVICLOOP_HERMES_PROFILE_ID, settings.CIVICLOOP_HERMES_PROFILE_REVISION)


def admitted_route(profile):
    if (profile.profile_id, profile.revision) == configured_default():
        return None
    routes = parse_routes(settings.CIVICLOOP_HERMES_EXTRA_ROUTES)
    route = routes.get(profile.model)
    if (
        profile.purpose != ModelProfile.Purpose.WORKFLOW
        or profile.provider not in (ModelProfile.Provider.HERMES, ModelProfile.Provider.OPENAI)
        or route is None
        or route.input_price != profile.input_price_microusd_per_million
        or route.output_price != profile.output_price_microusd_per_million
    ):
        raise ValueError("Model profile is not enrolled on an exact Hermes route")
    return route


def model_options():
    options = []
    for profile in ModelProfile.objects.filter(
        purpose=ModelProfile.Purpose.WORKFLOW,
        routingpolicy__purpose=ModelProfile.Purpose.WORKFLOW,
        input_price_microusd_per_million__isnull=False,
        output_price_microusd_per_million__isnull=False,
    ).order_by("model", "-revision")[:100]:
        try:
            route = admitted_route(profile)
        except ValueError:
            continue
        options.append(
            {
                "profile_id": profile.profile_id,
                "revision": profile.revision,
                "model": profile.model,
                "default": route is None,
            }
        )
    return options


def openai_catalog(administrator):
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
    with PostgresSecretStore().lease(
        _secret_reference(connection),
        caller_id=administrator.id,
        workflow_id=None,
        purpose=CONNECTION_TEST_PURPOSE,
        ttl=timedelta(seconds=15),
    ) as lease:
        return lease.use(_get_openai_models)


def _get_openai_models(credential):
    request = Request(
        "https://api.openai.com/v1/models",
        headers={
            "Authorization": "Bearer " + str(credential, "utf-8"),
            "Accept": "application/json",
        },
    )
    try:
        with build_opener(_NoRedirects()).open(request, timeout=10) as response:
            raw = response.read(524289)
            if response.status != 200 or len(raw) > 524288:
                raise SecretUnavailable()
        models = json.loads(raw)["data"]
        if type(models) is not list or len(models) > 1024:
            raise SecretUnavailable()
        return sorted(
            {
                row["id"]
                for row in models
                if type(row) is dict
                and type(row.get("id")) is str
                and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}", row["id"])
            }
        )
    except URLError, OSError, ValueError, KeyError, TypeError:
        raise SecretUnavailable() from None
    finally:
        request.headers.clear()
        request.unredirected_hdrs.clear()
