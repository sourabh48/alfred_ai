"""Static files the browser may keep (owner 2026-12-23, "APP BECOMING HEAVY").

Templates write `/static/app.js`; the loader below adds `?v=<hash of the file>` when a template is read, so a changed file always has
a new address and the ?v= numbers typed in templates no longer matter. Only an address carrying the current hash is kept for a year;
any other (an old page, the phone's service worker, a font inside a stylesheet) keeps the short time it had.
"""
import hashlib
import os
import re
from functools import lru_cache

from django.contrib.staticfiles import finders
from django.template.loaders.filesystem import Loader
from whitenoise.middleware import WhiteNoiseMiddleware
from whitenoise.storage import CompressedStaticFilesStorage

STATIC_URL = re.compile(r"""(?<=["'])/static/([\w./-]+)(?:\?v=[\w.]+)?(?=["'])""")


@lru_cache(maxsize=None)
def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()[:12]


def version(name):
    path = finders.find(name)
    return digest(path) if path and os.path.isfile(path) else ""


def versioned(text):
    def address(match):
        found = version(match[1])
        return f"/static/{match[1]}?v={found}" if found else match[0]
    return STATIC_URL.sub(address, text)


class VersionedLoader(Loader):
    def get_contents(self, origin):
        return versioned(super().get_contents(origin))


class KeptStaticFilesMiddleware(WhiteNoiseMiddleware):
    def __call__(self, request):
        response = super().__call__(request)
        asked = request.GET.get("v")
        # Development (autorefresh) may change a file while the server runs, so nothing is kept there. The hash is of the file
        # actually served: a collected copy that is behind the templates is never kept.
        if asked and not self.autorefresh and request.path_info in self.files and request.path_info.startswith(self.static_prefix):
            served = os.path.join(self.static_root, request.path_info.removeprefix(self.static_prefix))
            if os.path.isfile(served) and asked == digest(served):
                response["Cache-Control"] = "max-age=31536000, public, immutable"
        return response


class ChangedOnlyCompressedStorage(CompressedStaticFilesStorage):
    """collectstatic runs at every start, so only files that changed are compressed again."""

    def post_process(self, paths, dry_run=False, **options):
        def done(name):
            full = self.path(name)
            return os.path.exists(full + ".gz") and os.path.getmtime(full + ".gz") >= os.path.getmtime(full)
        yield from super().post_process({} if dry_run else {name: at for name, at in paths.items() if not done(name)}, dry_run, **options)
