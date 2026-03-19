def parse_271(raw_271: str):
    """
    Minimal 271 parser: extracts Part B signal and Therapy Used Amounts.
    - Part B active if any EB*A***MB appears
    - PT/Speech used from EB*D**AE*...*<AMT>
    - OT used from EB*D**AD*...*<AMT>
    """
    out = {"part_b_active": None, "pt_used": None, "ot_used": None, "notes": []}
    segs = [s for s in raw_271.replace("\n", "").split("~") if s]
    for s in segs:
        f = s.split("*")
        if f[0] == "EB" and len(f) > 4:
            if f[1] == "A" and f[4] == "MB":
                out["part_b_active"] = True
        if f[0] == "EB" and len(f) >= 8:
            stc = f[3]
            try:
                amt = float(f[7])
            except Exception:
                amt = None
            if stc == "AE" and amt is not None:
                out["pt_used"] = amt
            if stc == "AD" and amt is not None:
                out["ot_used"] = amt
        if f[0] == "MSG" and "Used Amount" in (f[1] if len(f) > 1 else ""):
            out["notes"].append(s)
    return out
