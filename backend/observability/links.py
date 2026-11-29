from urllib.parse import urlsplit

from django.conf import settings


def phoenix_url():
    value = settings.CIVICLOOP_PHOENIX_URL
    try:
        target = urlsplit(value)
    except ValueError:
        return None
    if target.scheme != "https" or not target.hostname or target.username or target.password:
        return None
    return value if not target.query and not target.fragment else None
