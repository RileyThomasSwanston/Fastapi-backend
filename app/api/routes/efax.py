from fastapi import APIRouter, UploadFile, Form
from app.services.efax.service import send_fax_service

router = APIRouter(prefix="/efax", tags=["eFax"])

@router.post("/send")
async def send_fax(
    to_number: str = Form(...),
    from_number: str = Form(...),
    cover_letter: str = Form(""),
    file: UploadFile = None
):
    return await send_fax_service(to_number, from_number, cover_letter, file)
