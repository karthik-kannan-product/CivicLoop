import getpass
import json
import sys

from django.core.management.base import BaseCommand, CommandError
from integrations.iterable_destinations import ENVIRONMENTS
from integrations.iterable_drafts import BASE_URLS, IterableDraftAdapter, IterableDraftError
from integrations.models import Provider
from integrations.secret_store import PostgresSecretStore


class Command(BaseCommand):
    help = "Verify an Iterable project and enroll its project-specific server-side key."

    def add_arguments(self, parser):
        parser.add_argument("environment", choices=ENVIRONMENTS)
        parser.add_argument("project_id", type=int)
        parser.add_argument("region", choices=tuple(BASE_URLS))

    def handle(self, *, environment, project_id, region, **options):
        if not sys.stdin.isatty():
            raise CommandError("Run from an interactive terminal.")
        if not 0 < project_id < 2**53:
            raise CommandError("Enter a valid project ID.")
        token = getpass.getpass("Iterable server-side API key: ")
        if not 0 < len(token) <= 1024 or any(not 33 <= ord(char) <= 126 for char in token):
            raise CommandError("Enter a valid API key.")
        try:
            IterableDraftAdapter().verify_project(token, region, (environment, project_id))
        except IterableDraftError:
            raise CommandError("Iterable could not confirm the selected project.") from None
        reference = PostgresSecretStore().put(
            provider=Provider.ITERABLE, scope=f"iterable_{environment}", value=token.encode("ascii")
        )
        self.stdout.write(
            json.dumps(
                {
                    environment: {
                        "project_id": project_id,
                        "region": region,
                        "credential_id": str(reference.id),
                    }
                }
            )
        )
