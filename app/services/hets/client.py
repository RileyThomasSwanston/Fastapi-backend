import httpx
from app.core.config import settings

class HETSClient:
    def __init__(self, base_url: str | None = None):
        self.base_url = base_url or settings.HETS_SOAP_URL

    async def send_270(self, edi_270: str) -> str:
        """
        Sends a 270 to your SOAP/MIME gateway. For production,
        point HETS_SOAP_URL at the certified CMS endpoint or
        your proxy that handles mTLS and SOAP wrapping.
        Returns a raw 271 (X12).
        """
        if not self.base_url:
            # Developer loopback: useful until CMS connectivity is set up
            return "ST*271*0001*005010X279A1~EB*A***MB~EB*D**AE*MB***500~MSG*Used Amount~EB*D**AD*MB***120~SE*6*0001~"

        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(self.base_url, content=edi_270.encode("utf-8"),
                                  headers={"Content-Type": "application/EDI-X12"})
            r.raise_for_status()
            return r.text
