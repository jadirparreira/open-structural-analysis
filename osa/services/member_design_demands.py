"""Independent maximum member demands from the current model analysis."""

from math import isfinite

from .result_service import ResultService


def member_design_demands(model, member_names) -> dict[str, float | None]:
    """Envelope the selected element's stations and load references in kN/kN·m.

    The analysis convention is positive compression and negative tension.
    Shear and moment demands are reported as nonnegative magnitudes.
    """
    fields = {
        "Vy": "shear_y", "Vz": "shear_z", "Mx": "torque",
        "My": "moment_y", "Mz": "moment_z",
    }
    maxima = dict.fromkeys(("Nc", "Nt", *fields))
    names = tuple(name for name in member_names if name in model.bars)
    for result in ResultService(model).current():
        for name in names:
            member = result.member_results.get(name) or {}
            samples = (*member.get("samples", ()), member.get("start", {}), member.get("end", {}))
            for sample in samples:
                axial = _number(sample.get("axial"))
                if axial is not None:
                    maxima["Nc"] = max(maxima["Nc"] or 0.0, axial, 0.0)
                    maxima["Nt"] = max(maxima["Nt"] or 0.0, -axial, 0.0)
                for demand, source in fields.items():
                    value = _number(sample.get(source))
                    if value is not None:
                        maxima[demand] = max(maxima[demand] or 0.0, abs(value))
    return maxima


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None
