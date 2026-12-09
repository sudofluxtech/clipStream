from django.conf import settings
from django.core.management.base import BaseCommand

from videos import storage


class Command(BaseCommand):
    help = "Create the private media container and configure CORS for direct browser uploads."

    def handle(self, *args, **options):
        store = storage.get_storage()
        store.ensure_container()
        self.stdout.write(self.style.SUCCESS(f"Container '{store.container}' is ready."))
        try:
            store.set_cors(settings.CORS_ALLOWED_ORIGINS)
            self.stdout.write(self.style.SUCCESS(f"Blob CORS set for: {settings.CORS_ALLOWED_ORIGINS}"))
        except Exception as exc:  # e.g. identity lacks permission; CORS can be set with az CLI instead
            self.stdout.write(self.style.WARNING(f"Could not set blob CORS ({exc}). Configure it with az CLI."))
