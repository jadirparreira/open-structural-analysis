"""Geometric quantities of modeled bars and plates, grouped by material type."""
from dataclasses import dataclass
from math import dist, isfinite

from osa.sections.properties import calculate_section_properties

from .memorial_description import _plate_area

_GRAVITY = 9.80665


@dataclass(frozen=True)
class MaterialQuantity:
    kind: str
    material: str
    description: str
    quantity: float | None
    length_m: float | None = None
    area_m2: float | None = None
    element_type: str = 'bar'


def _quantity(kind, volume, material_values):
    if volume is None or not isfinite(volume) or volume < 0:
        return None
    if kind in {'Concreto', 'Madeira'}:
        return volume
    if kind == 'Aço' and len(material_values) > 3:
        weight = float(material_values[3])
        if isfinite(weight) and weight > 0:
            return volume * weight * 1000 / _GRAVITY
    return None


def material_quantities(model):
    items = []
    for bar in model.bars.values():
        kind = model.material_types.get(bar.material, '')
        volume = length = None
        start, end = model.nodes.get(bar.start_node), model.nodes.get(bar.end_node)
        if start is not None and end is not None:
            length = dist((start.x, start.y, start.z), (end.x, end.y, end.z))
            try:
                area = calculate_section_properties(bar.section, bar.geometry_dict()).area_mm2 * 1e-6
                volume = area * length
            except (KeyError, TypeError, ValueError, ArithmeticError):
                pass
        values = model.materials.get(bar.material, ()) or bar.material_values
        description = (bar.profile or bar.section or 'Sem seção').strip()
        items.append(MaterialQuantity(kind, bar.material, description, _quantity(kind, volume, values), length))
    for plate in model.plates.values():
        kind = model.material_types.get(plate.material, '')
        area = _plate_area(plate.contour)
        volume = area * plate.thickness_mm / 1000
        values = model.materials.get(plate.material, ())
        thickness = f'{plate.thickness_mm:.2f}'.rstrip('0').rstrip('.').replace('.', ',')
        description = f'R {thickness}'
        items.append(MaterialQuantity(
            kind, plate.material, description, _quantity(kind, volume, values), area_m2=area, element_type='plate',
        ))
    return items
