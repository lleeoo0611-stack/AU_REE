"""Independent, read-only candidate discovery in native PDF layout text.

The scanner has no access to page labels, reference values or publication APIs.
"""

import re
from dataclasses import dataclass, replace
from decimal import Decimal

from domain.basis import assay_note, resolve_basis
from domain.checks import check_cerium, mass_balance
from domain.headers import header_field, research_column, source_units

from .resource_tables import assay_notes

_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_CLASS = r"Indicated|Measured|Inferred|Total"
_SCOPE = re.compile(
    r"\b(?:mineral resources?|resources? estimate|MRE|ore reserves?|exploration target)\b", re.I
)
_EXCLUDE = re.compile(r"\b(?:ore reserves?|exploration target|proved|probable)\b", re.I)
_PROSE = re.compile(
    rf"\b(?P<label>{_CLASS})\s+(?:Mineral\s+)?Resource\s+of\s+(?P<mass>{_NUMBER})\s*(?:Mt|million tonnes)\s*(?:@|at)\s*(?P<grade>{_NUMBER})\s*ppm\s+TREO\b"
    rf"(?:\s+and\s+(?P<subset>{_NUMBER})\s*ppm\s+TREO\s*[-−]\s*CeO2)?(?!\s*[-−+/])",
    re.I,
)


@dataclass(frozen=True)
class Observation:
    page: int
    line: int
    label: str
    scope: str
    headers: dict[str, str]
    fields: dict[str, str]

    group: str = ""
    columns: tuple[str, ...] = ()
    basis_conflict: bool = False

    def status(self) -> str:
        if self.basis_conflict:
            return "BASIS_CONFLICT"

        def n(name: str) -> Decimal:
            return Decimal(self.fields[name].replace(",", ""))

        if "treo_no_ce_ppm" in self.fields:
            if "treo_ppm" not in self.fields:
                return "BASIS_CONFLICT"
            try:
                check_cerium(n("treo_ppm"), n("treo_no_ce_ppm"))
            except ValueError:
                return "TREO_CONFLICT"
        if "contained_kt" in self.fields or "contained_t" in self.fields:
            if any(re.search(r"contained\s+reo\b", h, re.I) for h in self.headers.values()):
                return "BASIS_UNCONFIRMED"
            if "treo_y_ppm" in self.fields:
                return "BASIS_CONFLICT"
            ore = n("tonnage_mt") if "tonnage_mt" in self.fields else n("tonnage_t") / 1000000
            grade = n("treo_ppm") if "treo_ppm" in self.fields else n("treo_pct") * 10000
            kt = n("contained_kt") if "contained_kt" in self.fields else n("contained_t") / 1000
            if ore <= 0 or mass_balance(ore, grade, kt).status != "PASS":
                return "MASS_CONFLICT"
            return "MASS_PASS"
        return "LITERAL_ONLY"


def _columns(text: str) -> list[str]:
    return re.split(r"\s{2,}", text.strip())


def _key(header: str) -> str | None:
    # Keep mixed bases isolated as search leads. They cannot confirm total TREO.
    if "+" in header and header_field(header, "TREO+Y2O3") == "treo_ppm":
        return "treo_y_ppm" if source_units(header) == {"ppm"} else None
    if re.fullmatch(r"contained\s+REO[\s|(]+(?:[‘’']000 tonnes|kt|t)\)?", header, re.I):
        units = source_units(header)
        if units == {"kt"}:
            return "contained_kt"
        return "contained_t" if units == {"t"} else None
    mapped = research_column(header)
    if mapped is None:
        return None
    return {
        ("tonnage", "Mt"): "tonnage_mt",
        ("tonnage", "t"): "tonnage_t",
        ("treo", "%"): "treo_pct",
        ("treo", "ppm"): "treo_ppm",
        ("treo_no_ce", "ppm"): "treo_no_ce_ppm",
        ("contained_treo", "t"): "contained_t",
        ("contained_treo", "kt"): "contained_kt",
    }.get(mapped)


def _schema(headers: list[str]) -> dict[str, str]:
    schema = {}
    for h in headers:
        key = _key(h)
        if key:
            if key in schema:
                return {}
            schema[key] = h
        elif " share | % TREO" in h or re.search(r"(?i)(?:mreo|ndpr)\s*[:/]\s*treo", h):
            continue
        elif re.search(r"\b(?:TREO|Tonnes|Tonnage|Mass)\b", h, re.I) and "/" not in h:
            return {}
    for family in ({"tonnage_mt", "tonnage_t"}, {"treo_ppm", "treo_y_ppm", "treo_pct"}):
        if len(family & schema.keys()) != 1:
            return {}
    if {"contained_t", "contained_kt"} <= schema.keys():
        return {}
    return schema


def _header(lines: list[str], index: int) -> tuple[list[str], dict[str, str], int] | None:
    text = lines[index]
    if not re.search(r"\btreo\b", text, re.I):
        return None
    parts = _columns(text)
    if len(parts) < 3:
        return None
    if len(parts[-1].split()) >= 5 and not re.search(r"\b(?:treo|ppm|tonnes)\b", parts[-1], re.I):
        parts = parts[:-1]
    if schema := _schema(parts):
        return parts, schema, index
    bottom = index + 1
    if bottom < len(lines) and not lines[bottom].strip():
        bottom += 1
    if bottom >= len(lines):
        return None
    lower = _columns(lines[bottom])
    # A paired ppm / % TREO band denotes a concentration and a share of total.
    # Expand only when every extra subcolumn can be accounted for.
    if len(lower) > len(parts) and lower[0].casefold() == "category":
        expanded: list[str] = []
        for j, unit in enumerate(lower):
            if j and unit.casefold() == "% treo" and lower[j - 1].casefold() == "ppm":
                expanded.append(expanded[-1] + " share")
            elif len(parts) > 0:
                expanded.append(parts.pop(0))
            else:
                return None
        if parts:
            return None
        parts = expanded
    if len(lower) == len(parts) + 1 and "classification" in lower[0].casefold():
        parts = [""] + parts
    if len(lower) == len(parts) - 1 and re.search(
        r"category|project|classification|class", parts[0], re.I
    ):
        lower = [""] + lower
    if len(lower) != len(parts):
        return None
    merged = [" | ".join(x for x in pair if x) for pair in zip(parts, lower, strict=True)]
    schema = _schema(merged)
    return (merged, schema, bottom) if schema else None


def _table(lines: list[str], page: int, index: int, scope: str) -> list[Observation]:
    header = _header(lines, index)
    if not header:
        return []
    columns, schema, last = header
    out = []
    current = scope + " " + columns[0]
    for j in range(last + 1, len(lines)):
        raw = lines[j].strip()
        if not raw:
            continue
        values = _columns(raw)
        if (
            len(values) == len(columns) + 1
            and len(values[-1].split()) >= 3
            and not re.search(r"\d", values[-1])
        ):
            values = values[:-1]
        if _EXCLUDE.search(" ".join(values)) or re.search(
            r"\b(?:table\s+\d+|treo|notes?)\b", " ".join(values), re.I
        ):
            break
        if len(values) == 1 and not re.search(r"\d[.,]\d", raw) and len(raw) < 85:
            if _SCOPE.search(raw):
                current = scope + " " + raw
            continue
        if len(values) != len(columns):
            break
        label = values[0]
        if re.fullmatch(r"sub[ -]?total", label, re.I):
            continue
        if not re.fullmatch(_CLASS, label, re.I) and columns[0].casefold() != "project":
            break
        if not _SCOPE.search(current):
            continue
        mapped = dict(zip(columns, values, strict=True))
        fields = {k: mapped[h] for k, h in schema.items()}
        if all(re.fullmatch(_NUMBER, x) for x in fields.values()):
            out.append(
                Observation(page, j + 1, label, current, schema, fields, columns=tuple(columns))
            )
    return out


def _panels(lines: list[str], page: int, i: int, scope: str) -> list[Observation]:
    """Bind repeated panels to their own explicit units and classification band."""
    if i < 1 or i + 2 >= len(lines) or not re.search(r"\bTREO\b", lines[i], re.I):
        return []
    classes = _columns(lines[i - 1])
    if (
        len(classes) < 2
        or len(set(classes)) != len(classes)
        or not all(re.fullmatch(_CLASS, c, re.I) for c in classes)
    ):
        return []
    headings = _columns(lines[i])
    units = _columns(lines[i + 1])
    if len(headings) != len(units) + 1 or headings[0].casefold() not in {
        "type",
        "domain",
        "material",
    }:
        return []
    panels: list[list[str]] = []
    for name, unit in zip(headings[1:], units, strict=True):
        h = name + " | " + unit
        if _key(h) in {"tonnage_mt", "tonnage_t"}:
            panels.append([])
        if not panels:
            return []
        panels[-1].append(h)
    if len(panels) != len(classes) or not all(_schema(p) for p in panels):
        return []
    out = []
    for j in range(i + 2, len(lines)):
        values = _columns(lines[j])
        if len(values) != len(headings) or _EXCLUDE.search(lines[j]):
            break
        data = iter(values[1:])
        for group, panel in zip(classes, panels, strict=True):
            entries = {h: next(data) for h in panel}
            schema = _schema(panel)
            fields = {k: entries[h] for k, h in schema.items()}
            if all(re.fullmatch(_NUMBER, x) for x in fields.values()):
                out.append(Observation(page, j + 1, values[0], scope, schema, fields, group))
    return out


def _periods(lines: list[str], page: int, index: int) -> list[Observation]:
    columns = _columns(lines[index])
    if columns[0].casefold() != "metric" or index + 2 >= len(lines):
        return []
    mass, grade = (_columns(t) for t in lines[index + 1 : index + 3])
    if len(mass) != len(columns) or len(grade) != len(columns):
        return []
    if not re.fullmatch(r"global MRE tonnage", mass[0], re.I) or not re.fullmatch(
        r"global average TREO grade", grade[0], re.I
    ):
        return []
    out = []
    for period, ore, amount in zip(columns, mass, grade, strict=True):
        mt = re.fullmatch(rf"({_NUMBER})\s*Mt", ore)
        ppm = re.fullmatch(rf"({_NUMBER})\s*ppm", amount)
        if re.fullmatch(r"[A-Za-z]+ \d{4}", period) and mt and ppm:
            out.append(
                Observation(
                    page,
                    index + 2,
                    period,
                    "Global MRE",
                    {"tonnage_mt": mass[0], "treo_ppm": grade[0]},
                    {"tonnage_mt": mt[1], "treo_ppm": ppm[1]},
                )
            )
    return out


def layout_lines(body: str) -> list[str]:
    """Remove a separate prose column only at a consistent paragraph margin."""
    lines = body.splitlines()
    margins: dict[int, list[int]] = {}
    for i, line in enumerate(lines):
        for m in re.finditer(r" {6,}(?=\S)", line):
            x = m.end()
            if x > len(line) / 3 and len(line[x:].split()) >= 7 and re.match("[A-Za-z]", line[x:]):
                margins.setdefault(x, []).append(i)
    for x, indices in margins.items():
        for start, end in zip(indices, indices[2:], strict=False):
            if end - start <= 4:
                for i in range(start, end + 1):
                    if len(lines[i]) > x and not lines[i][x - 5 : x].strip():
                        lines[i] = lines[i][:x]
    return lines


def scan(text: str) -> list[Observation]:
    results: list[Observation] = []
    for page, body in enumerate(text.split("\f"), 1):
        if not re.search(r"\bTREO\b", body, re.I):
            continue
        first = len(results)
        lines = layout_lines(body)
        scope = ""
        for i, line in enumerate(lines):
            if _SCOPE.search(line):
                scope = " ".join(line.split())
            if _EXCLUDE.search(line):
                scope = ""
                continue
            for m in _PROSE.finditer(line):
                fields = {"tonnage_mt": m["mass"], "treo_ppm": m["grade"]}
                if m["subset"]:
                    fields["treo_no_ce_ppm"] = m["subset"]
                results.append(Observation(page, i + 1, m["label"], scope, {}, fields))
            if line.strip().casefold().startswith("metric"):
                results.extend(_periods(lines, page, i))
            if scope or "classification" in line.casefold():
                results.extend(_table(lines, page, i, scope))
            context = " ".join(" ".join(lines[max(0, i - 3) : i]).split())
            if (scope or re.search(r"\bresources?\b", context, re.I)) and not _EXCLUDE.search(
                context
            ):
                results.extend(_panels(lines, page, i, context))
        for pos in range(first, len(results)):
            row = results[pos]
            notes = assay_notes(lines, row.line) if row.line is not None else ()
            if assay_note(row.scope) and row.scope not in notes:
                notes += (row.scope,)
            if notes and not resolve_basis("TREO", notes).usable:
                results[pos] = replace(row, basis_conflict=True)
    return results


def select(rows: list[Observation], target: str, fields: list[str]) -> Observation:
    """Filter declared fields and row labels, never use reference coordinates or values."""
    required = set(fields)
    if not required or len(required) != len(fields):
        raise ValueError("INVALID_FIELDS")
    matches = rows
    group = re.search(rf"\b({_CLASS})\s+group\b", target, re.I)
    if group:
        matches = [r for r in matches if group[1].casefold() == r.group.casefold()]
        target = target[: group.start()] + target[group.end() :]
    elif any(r.group for r in matches):
        matches = [r for r in matches if not r.group]
    table = re.search(r"\btable\s+(\d+)\b", target, re.I)
    if table:
        matches = [r for r in matches if re.search(r"\btable\s+" + table[1] + r"\b", r.scope, re.I)]
        target = target[: table.start()] + target[table.end() :]
    named = re.match(
        rf"^([A-Z][\w-]*(?: [A-Z][\w-]*)*)\s+(?:{_CLASS}|mass)\b", target.strip(), re.I
    )
    if named and not named[1].casefold().startswith(("select ", "fy", "total row")):
        matches = [
            r
            for r in matches
            if re.search(r"\b" + re.escape(named[1]) + r"\b", r.scope + " " + r.label, re.I)
        ]
    for token in re.findall(rf"\b(?:{_CLASS}|FY\d+|[a-z]+ 20\d\d)\b", target, re.I):
        if re.fullmatch(_CLASS, token, re.I):
            matches = [r for r in matches if r.label.casefold() == token.casefold()]
        else:
            matches = [
                r
                for r in matches
                if re.search(r"\b" + re.escape(token) + r"\b", r.scope + " " + r.label, re.I)
            ]
    # Select a distinct scope before comparing units. A neighbouring panel
    # cannot explain a conflict in the requested deposit or scenario.
    compatible = [r for r in matches if required <= r.fields.keys()]
    if (
        not compatible
        and "contained_kt" in required
        and any("contained_t" in r.fields and r.status() == "MASS_CONFLICT" for r in matches)
    ):
        raise ValueError("CONTAINED_UNIT_CONFLICT")
    matches = compatible
    if len(matches) != 1:
        raise ValueError("AMBIGUOUS_RESOURCE_TABLE" if matches else "NO_RESOURCE_TABLE")
    return matches[0]
