from datetime import date
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine
from app.services.hets.x12_270_builder import build_270_therapy_usage
from app.services.hets.client import HETSClient
from app.services.hets.parse_271 import parse_271

router = APIRouter(prefix="/medicare", tags=["medicare"])

class MedicareCheckIn(BaseModel):
    mbi: str
    first_name: str
    last_name: str
    dob: date

@router.post("/hets/check")
async def hets_check(body: MedicareCheckIn):
    edi = build_270_therapy_usage(
        sender_id=settings.HETS_SENDER_ID,
        receiver_id=settings.HETS_RECEIVER_ID,
        provider_npi=settings.HETS_PROVIDER_NPI,
        tax_id=settings.HETS_TAX_ID,
        mbi=body.mbi, first_name=body.first_name, last_name=body.last_name, dob=body.dob,
    )
    client = HETSClient()
    try:
        raw_271 = await client.send_270(edi)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"HETS transport failed: {e}")

    parsed = parse_271(raw_271)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO hets_transactions
            (mbi, first_name, last_name, dob, raw_270, raw_271, pt_used, ot_used, part_b_active, response_summary)
            VALUES (:mbi,:first,:last,:dob,:r270,:r271,:pt,:ot,:pba,:sum)
        """), dict(
            mbi=body.mbi, first=body.first_name, last=body.last_name, dob=body.dob,
            r270=edi, r271=raw_271, pt=parsed.get("pt_used"), ot=parsed.get("ot_used"),
            pba=1 if parsed.get("part_b_active") else 0,
            sum=str(parsed),
        ))
    return {"sent_270": edi, "parsed": parsed, "raw_271": raw_271}
