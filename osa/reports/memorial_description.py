"""Descrição automática do modelo em texto editável."""

from collections import defaultdict
from math import dist

import numpy as np

DESCRIPTION_CATEGORIES = (
    "Elementos de concreto armado", "Perfis de aço laminados",
    "Perfis de aço formados a frio", "Tubos de aço", "Barras de aço",
    "Elementos de madeira", "Outros elementos",
)
PLATE_CATEGORIES = ("Placas de concreto", "Placas de aço", "Placas de madeira", "Outras placas")


def _number(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def _plate_area(contour) -> float:
    points = np.asarray(contour, dtype=float)
    if len(points) < 3:
        return 0.0
    points = points - points[0]
    return float(np.linalg.norm(np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0)) / 2)


def description_text(model, qualitative: str = "") -> str:
    paragraphs = [qualitative.strip()] if qualitative.strip() else []
    if model is None:
        return "\n\n".join(paragraphs)
    points = [(node.x, node.y, node.z) for node in model.nodes.values()]
    plates = getattr(model, "plates", {})
    for plate in plates.values():
        points.extend(plate.contour)
    summary = []
    if points:
        limits = [
            f"{axis} de {_number(min(point[index] for point in points))} m "
            f"a {_number(max(point[index] for point in points))} m"
            for index, axis in enumerate("XYZ")
        ]
        summary.append(f"Os limites envolventes do modelo são {limits[0]}, {limits[1]} e {limits[2]}.")
    nodes, bars, plate_count = len(model.nodes), len(model.bars), len(plates)
    supports = sum(1 for node in model.nodes.values() if any(node.supports))
    summary.append(
        f"O modelo é composto por {nodes} {'nó' if nodes == 1 else 'nós'}, "
        f"{bars} {'barra analítica' if bars == 1 else 'barras analíticas'} e "
        f"{plate_count} {'placa' if plate_count == 1 else 'placas'}, "
        f"com {supports} {'nó' if supports == 1 else 'nós'} com restrições de apoio."
    )
    paragraphs.append(" ".join(summary))
    groups = {category: defaultdict(list) for category in DESCRIPTION_CATEGORIES}
    for member in model.bars.values():
        family = member.section or "Sem seção"
        material_type = model.material_types.get(member.material, "")
        category = "Outros elementos"
        if material_type == "Concreto":
            category = "Elementos de concreto armado"
        elif material_type == "Madeira":
            category = "Elementos de madeira"
        elif material_type in ("Aço", ""):
            if family.endswith(" Laminado"):
                category = "Perfis de aço laminados"
            elif family.endswith(" Formado"):
                category = "Perfis de aço formados a frio"
            elif family.startswith("Tubular "):
                category = "Tubos de aço"
            elif family.startswith("Barra "):
                category = "Barras de aço"
        material = member.material if material_type == "Madeira" else ""
        groups[category][(family, member.profile or "--", material)].append(member)
    if bars:
        paragraphs.append(
            "Os quantitativos por seção a seguir referem-se às barras analíticas do modelo. "
            "As dimensões das seções são indicadas em milímetros e os comprimentos totais em metros."
        )
    for category, profiles in groups.items():
        if not profiles:
            continue
        paragraphs.append(category)
        items = []
        for (family, profile, material), members in sorted(profiles.items()):
            length = 0.0
            for member in members:
                start, end = model.nodes.get(member.start_node), model.nodes.get(member.end_node)
                if start is not None and end is not None:
                    length += dist((start.x, start.y, start.z), (end.x, end.y, end.z))
            label = profile if profile != "--" else family
            if material:
                label += f" — {material}"
            count = len(members)
            items.append(
                f"• {label}: {count} {'barra' if count == 1 else 'barras'} "
                f"({_number(length)} m)."
            )
        paragraphs.append("\n".join(items))
    plate_groups = {category: defaultdict(list) for category in PLATE_CATEGORIES}
    for plate in plates.values():
        category = {
            "Concreto": "Placas de concreto", "Aço": "Placas de aço", "Madeira": "Placas de madeira",
        }.get(model.material_types.get(plate.material), "Outras placas")
        plate_groups[category][(plate.material, plate.thickness_mm)].append(plate)
    if plates:
        paragraphs.append(
            "As placas são agrupadas por material e espessura. R identifica a seção transversal retangular. "
            "As espessuras são indicadas em milímetros "
            "e as áreas totais em metros quadrados, calculadas a partir dos contornos das placas do modelo."
        )
    for category, properties in plate_groups.items():
        if not properties:
            continue
        paragraphs.append(category)
        items = []
        for (material, thickness), members in sorted(properties.items()):
            area = sum(_plate_area(plate.contour) for plate in members)
            count = len(members)
            items.append(
                f"• {material}, R {_number(thickness)} mm: "
                f"{count} {'placa' if count == 1 else 'placas'} (área total {_number(area)} m²)."
            )
        paragraphs.append("\n".join(items))
    return "\n\n".join(paragraphs)
