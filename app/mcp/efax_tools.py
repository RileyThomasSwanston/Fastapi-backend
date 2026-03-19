# app/mcp/efax_tools.py
import os
from typing import Dict, Any
from app.services.efax.service import send_fax_service

async def send_fax(
    to_number: str,
    from_number: str,
    cover_letter: str = "",
    file_path: str = "",
) -> Dict[str, Any]:
    """
    Send a fax via Fax.Plus.
    - to_number: recipient fax number (E.164, e.g. +15551234567)
    - from_number: your provisioned Fax.Plus number (E.164)
    - cover_letter: optional text to prepend as a first page
    - file_path: path to a PDF file to send
    """
    if not file_path:
        return {"error": "file_path required"}
    if not os.path.exists(file_path):
        return {"error": f"file not found: {file_path}"}

    # Wrap the file bytes in an object that exposes an async .read() like UploadFile
    class _DummyFile:
        def __init__(self, path: str):
            self._path = path
        async def read(self) -> bytes:
            with open(self._path, "rb") as f:
                return f.read()

    return await send_fax_service(
        to_number=to_number,
        from_number=from_number,
        cover_letter=cover_letter or "",
        file=_DummyFile(file_path),
    )
