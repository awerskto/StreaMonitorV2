"""HTTP Basic auth shared by every route that needs it.

This used to live as a closure inside `HTTPManager.run()`, which made it
impossible to reuse from a Blueprint. The behaviour is unchanged: when
WEBSERVER_PASSWORD is empty no authentication is required, otherwise the
credentials must be "admin" plus the configured password.
"""
from functools import wraps
from secrets import compare_digest
from urllib.parse import urlsplit

from flask import request

import parameters

# The header the single page application sends with every request. A request
# without it is not simple for the browser: the header cannot be added by a
# form or by an image, so a foreign page cannot make the browser send it.
X_REQUESTED_WITH = 'X-Requested-With'
X_REQUESTED_WITH_VALUE = 'strea'


def check_auth(username, password):
    if parameters.WEBSERVER_PASSWORD == "":
        return True
    return username == 'admin' and compare_digest(password, parameters.WEBSERVER_PASSWORD)


def login_required(f):
    @wraps(f)
    def wrapped_view(*args, **kwargs):
        if parameters.WEBSERVER_PASSWORD != "":
            auth = request.authorization
            if not (auth and check_auth(auth.username, auth.password)):
                return ('Unauthorized', 401, {
                    'WWW-Authenticate': 'Basic realm="Login Required"'
                })
        return f(*args, **kwargs)

    return wrapped_view


def _origin_key(value):
    """(scheme, host, port) of an origin, with default ports filled in."""
    parts = urlsplit((value or '').strip())
    if not parts.scheme or not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    port = parts.port
    if port is None:
        if scheme == 'https':
            port = 443
        elif scheme == 'http':
            port = 80
    return scheme, parts.hostname.lower(), port


def csrf_protect(f):
    """Reject the requests that a foreign page could make.

    Basic authentication is sent by the browser on its own, so a page on
    another origin could start a streamer or delete a recording. Two checks
    stop that:

    * the request has to carry the header of the application, which a form
      or an image cannot set,
    * the origin, when the browser sends one, has to be the origin of the
      request. Behind a reverse proxy the scheme and host come from the
      forwarding headers (see ProxyFix in HTTPManager.run).
    """
    @wraps(f)
    def wrapped_view(*args, **kwargs):
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if request.headers.get(X_REQUESTED_WITH) != X_REQUESTED_WITH_VALUE:
                return ('Forbidden', 403, {
                    'X-Content-Type-Options': 'nosniff'
                })
            origin = request.headers.get('Origin')
            if origin:
                expected = _origin_key(request.host_url)
                if expected is None or _origin_key(origin) != expected:
                    return ('Forbidden', 403, {
                        'X-Content-Type-Options': 'nosniff'
                    })
        return f(*args, **kwargs)

    return wrapped_view
