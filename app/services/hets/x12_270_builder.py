from datetime import datetime, date

def _fmt_date(d: date) -> str:
    return d.strftime("%Y%m%d")

def build_270_therapy_usage(*, sender_id: str, receiver_id: str,
                            provider_npi: str, tax_id: str,
                            mbi: str, first_name: str, last_name: str, dob: date) -> str:
    """
    Minimal 005010X279A1 270 that asks for:
      - Part B eligibility (STC 30)
      - Therapy used amounts: AD (OT) and AE (PT/Speech combined)
    """
    now = datetime.utcnow()
    ctl = now.strftime("%H%M%S")
    ymd = now.strftime("%Y%m%d")
    icn = now.strftime("%Y%m%d%H%M%S")

    segs = []
    segs.append(f"ISA*00*          *00*          *ZZ*{sender_id:>15}*ZZ*{receiver_id:>15}*{ymd}*{ctl}*^*00501*{icn}*0*T*:~")
    segs.append(f"GS*HS*{sender_id}*{receiver_id}*{ymd}*{ctl}*1*X*005010X279A1~")
    segs.append("ST*270*0001*005010X279A1~")
    segs.append(f"BHT*0022*13*{icn}*{ymd}*{ctl}~")
    segs.append("HL*1**20*1~")
    segs.append(f"NM1*PR*2*CENTERS FOR MEDICARE & MEDICAID SERVICES*****PI*{receiver_id}~")
    segs.append("HL*2*1*21*1~")
    segs.append(f"NM1*1P*2*AXIOM HEALTH MANAGEMENT*****XX*{provider_npi}~")
    segs.append(f"REF*TJ*{tax_id}~")
    segs.append("HL*3*2*22*0~")
    segs.append(f"NM1*IL*1*{last_name}*{first_name}****MI*{mbi}~")
    segs.append(f"DMG*D8*{_fmt_date(dob)}*U~")
    segs.append("EQ*30~")
    segs.append("EQ*AD~")
    segs.append("EQ*AE~")
    segs.append("SE*{}*0001~".format(len(segs) - 2))
    segs.append("GE*1*1~")
    segs.append(f"IEA*1*{icn}~")
    return "".join(segs)
