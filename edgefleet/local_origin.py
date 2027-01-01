"""Bound the loopback HTTP application to its configured numeric origin.

This is browser-request hardening for a synthetic local demo, not
authentication, encryption, a sandbox or protection from local processes.
"""
from starlette.responses import JSONResponse


class LocalOriginMiddleware:
    def __init__(self, app, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("port must be an integer from 1 to 65535")
        self.app = app
        host = b"127.0.0.1"
        explicit = host + b":" + str(port).encode("ascii")
        self.hosts = (host, explicit) if port == 80 else (explicit,)
        self.origin = b"http://" + (host if port == 80 else explicit)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers", ())
        hosts = [v for k, v in headers if k.lower() == b"host"]
        origins = [v for k, v in headers if k.lower() == b"origin"]
        fetch_sites = [v for k, v in headers if k.lower() == b"sec-fetch-site"]
        # Do not derive trust from Host, Origin or forwarded headers.
        # No Origin is normal for direct navigation and local CLI clients.
        if (len(hosts) != 1 or hosts[0] not in self.hosts
                or (origins and (len(origins) != 1 or origins[0] != self.origin))
                or (fetch_sites and (len(fetch_sites) != 1 or
                    fetch_sites[0] not in (b"none", b"same-origin")))):
            response = JSONResponse(
                {"error": "local_origin_required", "synthetic": True},
                status_code=403,
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
