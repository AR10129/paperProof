"""Risk flags of a contract (PIPELINE_CONTRACTS §7, ADR-0023). Each one points at the text it is about."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from paperproof_worker.validate.pipeline import Flag, ValidatedField

# "No later than 30 days before the end" leaves little time to notice the date; a person should know it.
SHORT_NOTICE_DAYS = 30
REQUIRED = ("parties", "governing_law")


def contract_flags(
    fields: dict[str, ValidatedField], structure: list[dict[str, Any]], new_flag: type[Flag]
) -> list[Flag]:
    out: list[Flag] = []

    def found(name: str) -> ValidatedField | None:
        f = fields.get(name)
        return f if f and f.status != "not_found" else None

    def flag(code: str, severity: str, message: str, *names: str) -> None:
        evidence = [e for n in names if (f := found(n)) for e in f.evidence]
        out.append(new_flag(code, severity, message, names, evidence))

    for name in REQUIRED:
        if not found(name):
            flag("MISSING_FIELD", "medium", f"{name} was not found", name)

    if not found("liability_cap"):
        flag("NO_LIABILITY_CAP", "medium", "no limit on liability was found", "liability_cap")
    elif found("uncapped_liability"):
        flag("UNCAPPED_LIABILITY", "medium", "some liability is excluded from the cap", "uncapped_liability")

    if found("auto_renewal"):
        notice = found("renewal_notice_days")
        if notice is None:
            msg = "the agreement renews by itself and no notice period to stop it was found"
            flag("AUTO_RENEWAL_NO_NOTICE", "medium", msg, "auto_renewal", "renewal_notice_days")
        elif isinstance(notice.value, int) and notice.value <= SHORT_NOTICE_DAYS:
            msg = f"the agreement renews by itself; the notice period is only {notice.value} days"
            flag("AUTO_RENEWAL_SHORT_NOTICE", "medium", msg, "auto_renewal", "renewal_notice_days")
        else:
            flag("AUTO_RENEWAL", "low", "the agreement renews by itself", "auto_renewal")

    if found("non_compete"):
        flag("NON_COMPETE", "medium", "a party may not compete", "non_compete")

    start, end = (f.value if (f := found(n)) else None for n in ("effective_date", "expiration_date"))
    if start and end and end < start:
        msg = f"ends {end}, before it starts {start}"
        flag("ENDS_BEFORE_START", "high", msg, "effective_date", "expiration_date")

    out += _amendment_flags(fields, structure, flag_type=new_flag)
    return out


def _where(origin: dict[str, Any]) -> str:
    part = (origin.get("part") or f"the {origin['kind']}")[:80]
    return f"{part}, section {origin['section']}" if origin.get("section") else str(part)


def _amendment_flags(
    fields: dict[str, ValidatedField], structure: list[dict[str, Any]], flag_type: type[Flag]
) -> list[Flag]:
    out = []
    if structure and structure[0]["kind"] == "amendment":
        msg = (
            "this file amends an agreement that is not in it; terms the amendment does not repeat are missing"
        )
        out.append(flag_type("BASE_AGREEMENT_MISSING", "medium", msg))
    for name, f in fields.items():
        origin = f.origin or {}
        if old := origin.get("replaces"):
            msg = f"{name} is from {_where(origin)}; it replaces {_where(old)}"
            out.append(flag_type("AMENDED_TERM", "medium", msg, (name,), f.evidence))
        if by := origin.get("changed_by"):
            msg = f"{', '.join(by)} changes the section {name} is from; no new value was read"
            out.append(flag_type("AMENDED_SECTION", "high", msg, (name,), f.evidence))
        if other := origin.get("differs"):
            more = f" and {len(other) - 2} more" if len(other) > 2 else ""
            msg = f"{name} is different in {', '.join(_where(o) for o in other[:2])}{more}"
            out.append(flag_type("EXHIBIT_DIFFERS", "low", msg, (name,), f.evidence))
    return out
