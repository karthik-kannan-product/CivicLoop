"""Resolve an owner-reviewed, project-specific Iterable credential."""

import json
import os
from uuid import UUID

from django.core.exceptions import PermissionDenied

from integrations.iterable_drafts import BASE_URLS
from integrations.models import (
    ConnectionState,
    EncryptedSecret,
    IntegrationConnection,
    Provider,
    SecretStatus,
)
from integrations.types import SecretReference

ENVIRONMENTS = ("sandbox", "production")


def configured_destinations():
    raw = os.environ.get("CIVICLOOP_ITERABLE_DESTINATIONS", "")
    if not raw:
        return {}
    try:
        values = json.loads(raw)
        if type(values) is not dict or set(values) - set(ENVIRONMENTS):
            raise ValueError
        destinations = {}
        for name, value in values.items():
            if type(value) is not dict or set(value) != {"project_id", "region", "credential_id"}:
                raise ValueError
            project_id = value["project_id"]
            if type(project_id) is not int or not 0 < project_id < 2**53:
                raise ValueError
            if value["region"] not in BASE_URLS:
                raise ValueError
            destinations[name] = {**value, "credential_id": str(UUID(value["credential_id"]))}
        for key in ("project_id", "credential_id"):
            if len({value[key] for value in destinations.values()}) != len(destinations):
                raise ValueError
        return destinations
    except (AttributeError, TypeError, ValueError):
        raise PermissionDenied("Invalid server Iterable destination configuration.") from None


def _reference(secret):
    return SecretReference(
        id=secret.pk, provider=secret.provider, scope=secret.scope, version=secret.version
    )


def bind_destination(name, project_id, region):
    if type(name) is not str or name not in ENVIRONMENTS or type(project_id) is not int:
        raise PermissionDenied("Select an exact Iterable destination.")
    config = configured_destinations().get(name)
    if not config or config["project_id"] != project_id or config["region"] != region:
        raise PermissionDenied("The selected Iterable project has changed.")
    secret = _destination_secret(name, config)
    if secret is None:
        raise PermissionDenied("The selected Iterable project credential is unavailable.")
    return {
        "environment": name,
        "project_id": project_id,
        "credential_id": str(secret.pk),
        "credential_version": secret.version,
    }


def _destination_secret(name, config):
    return EncryptedSecret.objects.filter(
        pk=config["credential_id"],
        provider=Provider.ITERABLE,
        scope=f"iterable_{name}",
        status=SecretStatus.ACTIVE,
    ).first()


def destination_options():
    configs = configured_destinations()
    return [
        {
            "environment": name,
            "project_id": config["project_id"],
            "region": config["region"],
            "available": _destination_secret(name, config) is not None,
        }
        for name, config in configs.items()
    ]


def credential_for(configuration):
    region = configuration["region"]
    binding = configuration.get("destination")
    if binding is not None:
        current = bind_destination(binding["environment"], binding["project_id"], region)
        if binding != current:
            raise PermissionDenied("The reviewed Iterable credential has changed.")
        return SecretReference(
            id=UUID(binding["credential_id"]),
            provider=Provider.ITERABLE,
            scope=f"iterable_{binding['environment']}",
            version=binding["credential_version"],
        )
    connection = (
        IntegrationConnection.objects.select_related("secret")
        .filter(
            provider=Provider.ITERABLE,
            state=ConnectionState.HEALTHY,
            secret__provider=Provider.ITERABLE,
            secret__status=SecretStatus.ACTIVE,
        )
        .first()
    )
    if connection is None or region != connection.configuration.get("region"):
        raise PermissionDenied("The reviewed region does not match the legacy connection.")
    return _reference(connection.secret)
