import re


def title(state: str, raw: str) -> str:
    value = raw.upper().strip()
    if state == "WA":
        wa = re.fullmatch(r"([EMGPL])\s*([0-9]{1,2})\s*/\s*([0-9]+)", value)
        if wa and int(wa[2]) and int(wa[3]):
            return f"{wa[1]} {int(wa[2]):02}/{int(wa[3])}"
    if state == "SA":
        sa = re.fullmatch(r"EL\s*([0-9]+)", value)
        if sa and int(sa[1]):
            return f"EL {int(sa[1])}"
    raise ValueError("Unsupported title for jurisdiction")
