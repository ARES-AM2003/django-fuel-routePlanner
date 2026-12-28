import functools
import math
import threading
import time

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse


WINDOW_SECONDS = 60
_lock = threading.Lock()


def rate_limit(view):
    """At most RATE_LIMIT_PER_MINUTE requests per client IP in any 60 seconds."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        # REMOTE_ADDR, not X-Forwarded-For, which any client can fake
        key = f"ratelimit:{request.META.get('REMOTE_ADDR', '')}"
        # counted per process; use a shared cache (Redis) with several workers
        with _lock:
            now = time.monotonic()
            recent = [t for t in cache.get(key, []) if now - t < WINDOW_SECONDS]
            allowed = len(recent) < settings.RATE_LIMIT_PER_MINUTE
            if allowed:
                cache.set(key, [*recent, now], WINDOW_SECONDS)
        if allowed:
            return view(request, *args, **kwargs)
        wait = math.ceil(WINDOW_SECONDS - (now - recent[0])) if recent else WINDOW_SECONDS
        response = JsonResponse({"error": f"Too many requests. Try again in {wait} seconds."}, status=429)
        response["Retry-After"] = str(wait)
        return response

    return wrapped
