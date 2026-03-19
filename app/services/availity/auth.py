import time, httpx
from app.core.config import settings

_token: str | None = None
_expiry = 0.0

async def get_availity_token() -> str:
    """Return a cached Bearer token; refresh ~30s before expiry."""
    global _token, _expiry
    now = time.time()
    if _token and now < _expiry - 30:
        return _token
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(
            settings.AVAILITY_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "client_credentials",
                "client_id": settings.AVAILITY_CLIENT_ID,
                "client_secret": settings.AVAILITY_CLIENT_SECRET,
                "scope": "hipaa",
            },
        )
        r.raise_for_status()
        j = r.json()
        _token = j["access_token"]
        _expiry = now + int(j.get("expires_in", 300))
        return _token
