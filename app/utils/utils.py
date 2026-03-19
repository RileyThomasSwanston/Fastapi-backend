from fastapi.responses import Response

def xml_response(twiml: str) -> Response:
    """Return TwiML with correct content-type and charset for Twilio."""
    return Response(
        content=twiml.strip(),
        media_type="text/xml; charset=utf-8",
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
