import os
import tempfile
import logging
from faxplus.configuration import Configuration
from faxplus.api_client import ApiClient
from faxplus.api.files_api import FilesApi
from faxplus.api.outbox_api import OutboxApi
from faxplus.models.payload_outbox import PayloadOutbox
from faxplus.models.outbox_comment import OutboxComment
from faxplus.rest import ApiException
from app.utils.pdf_utils import prepend_cover_letter_pdf
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from app.core.config import settings

logger = logging.getLogger(__name__)

def create_cover_letter_pdf(text: str) -> str:
    """Generate a temporary PDF file with the cover letter text."""
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    c = canvas.Canvas(path, pagesize=letter)
    width, height = letter
    c.setFont("Helvetica", 12)
    
    y = height - 50
    for line in text.splitlines():
        c.drawString(50, y, line)
        y -= 20
    c.save()
    return path

async def send_fax_service(to_number: str, from_number: str, cover_letter: str | None, file) -> dict:
    """
    Uploads file (and optionally prepends cover letter page) to Fax.Plus
    and sends the fax.
    """
    try:
        # Configure Fax.Plus client
        configuration = Configuration()
        configuration.host = settings.FAXPLUS_API_HOST
        configuration.access_token = settings.FAXPLUS_ACCESS_TOKEN

        if not configuration.access_token:
            return {"error": "Missing FAXPLUS_ACCESS_TOKEN in environment"}

        api_client = ApiClient(configuration)
        files_api = FilesApi(api_client)
        outbox_api = OutboxApi(api_client)

        uploaded_paths = []

        # STEP 1a: Handle cover letter → generate PDF if not empty
        if cover_letter.strip():
            cover_pdf = create_cover_letter_pdf(cover_letter)
            uploaded_cover = files_api.upload_file(user_id="self", fax_file=cover_pdf)
            uploaded_paths.append(uploaded_cover.path)

        # STEP 1b: Handle main file
        if file:
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                tmp.write(await file.read())
                tmp.flush()
                uploaded_file = files_api.upload_file(user_id="self", fax_file=tmp.name)
                uploaded_paths.append(uploaded_file.path)

        if not uploaded_paths:
            return {"error": "No documents to send"}

        # STEP 2: Build fax payload
        payload = PayloadOutbox(
            from_number=from_number,
            to=[to_number],
            files=uploaded_paths,  # cover first, then uploaded doc
            return_ids=True,
        )

        logger.info(f"FAX REQUEST OBJECT: {payload.__dict__}")

        # STEP 3: Send fax
        response = outbox_api.send_fax(user_id="self", body=payload)
        logger.info(f"FAX RESPONSE: {response.__dict__}")

        return {
            "upload_paths": uploaded_paths,
            "fax_ids": getattr(response, "ids", {}),
            "status": getattr(response, "status", "queued")
        }

    except ApiException as e:
        logger.error(f"Fax.Plus API error: {e.body}")
        return {"error": f"Fax.Plus API error: {e.body}"}
    except Exception as e:
        logger.exception("General error")
        return {"error": str(e)}
