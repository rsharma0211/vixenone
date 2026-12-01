from typing import Optional
from fastapi import Request


def get_client_ip(request: Request) -> Optional[str]:
    """Read the visitor IP from X-Forwarded-For (first address, trimmed) or direct client."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        host = request.client.host.strip()
        if host:
            return host
    return None
