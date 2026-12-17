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


# These identifiers support research search only. Publication still uses title().
_SERIES = {
    "SA": ("ML", "EL"),
    "VIC": ("MIN", "RL", "EL"),
    "NSW": ("ML", "EL"),
    "NT": ("EL", "ML"),
    "QLD": ("EPM", "ML", "MDL"),
}


def research_title(state: str, raw: str) -> str:
    if state == "WA" or (state == "SA" and raw.strip().upper().startswith("EL")):
        return title(state, raw).replace(" ", "")
    value = raw.strip().upper()
    if state == "TAS":
        m = re.fullmatch(r"(EL|RL)\s*([0-9]{1,6})/((?:19|20)[0-9]{2})", value)
        if m and int(m[2]):
            return f"{m[1]}{int(m[2])}/{m[3]}"
    match = re.fullmatch(r"([A-Z]+)\s*([0-9]{1,8})", value)
    if match and match[1] in _SERIES.get(state, ()) and int(match[2]):
        return match[1] + str(int(match[2]))
    raise ValueError("Unsupported research title for jurisdiction")
