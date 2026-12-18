"""Conversão entre o agregado de domínio e o formato de projeto."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from itertools import product
from math import floor, isfinite
import base64
import hashlib
import copy
import math
from typing import Any

from osa.domain import (
    Action,
    ActionDefinition,
    ActionGroup,
    AnalysisResult,
    Bar,
    DetailEndCut,
    LoadCase,
    LoadCombination,
    Node,
    NodeComponentAssignment,
    ReferenceAxis,
    RigidBar,
    StructuralModel,
)
from osa.domain.model import SCENE_VISIBILITY_DEFAULTS
from osa.domain.errors import DuplicateNodeCoordinatesError

from .drawing_reference import dump_reference, load_reference

FORMAT_V1 = "open-structural-analysis/v1"
FORMAT_V2 = "open-structural-analysis/v2"
ANALYSIS_AXES = "osa-z-up-v1"
FORMED_FACTOR_AXES = "reference-y-z-v1"


def _coordinate_cell(coordinates: tuple[float, ...], width: float) -> tuple[int, ...]:
    cells = []
    for value in coordinates:
        scaled = value / width
        if isfinite(scaled):
            cells.append(floor(scaled))
        else:
            # Preserve support for finite coordinates near the float range.
            numerator, denominator = value.as_integer_ratio()
            width_numerator, width_denominator = width.as_integer_ratio()
            cells.append((numerator * width_denominator) // (denominator * width_numerator))
    return tuple(cells)


def _node_component(value: Any) -> NodeComponentAssignment | None:
    if value is None:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("component_id"), str):
        raise ValueError("A configuração do componente do nó é inválida.")
    parameters = value.get("parameters", ())
    if isinstance(parameters, dict):
        parameters = tuple(parameters.items())
    return NodeComponentAssignment(
        value["component_id"], tuple((str(key), parameter) for key, parameter in parameters),
    )


class ProjectSerializer:
    @staticmethod
    def _material_values(values: Any, *, default_strength=(0.0, 0.0)) -> tuple[float, ...]:
        """Normaliza materiais legados e fy/fu para kN/m²."""
        raw = tuple(float(value) for value in values)
        if len(raw) not in (4, 6):
            raise ValueError("As propriedades do material são inválidas.")
        elastic_modulus, shear_modulus, poisson_ratio, unit_weight = raw[:4]
        fy_kn_m2, fu_kn_m2 = raw[4:6] if len(raw) == 6 else default_strength
        # Projects written by the first material-strength implementation stored MPa.
        if len(raw) == 6 and 0.0 < fy_kn_m2 < 1000.0 and 0.0 < fu_kn_m2 < 1000.0:
            fy_kn_m2 *= 1000.0
            fu_kn_m2 *= 1000.0
        if elastic_modulus < 1e5 and shear_modulus < 1e5 and unit_weight > 100.0:
            return (
                elastic_modulus * 1e6,
                shear_modulus * 1e6,
                poisson_ratio,
                unit_weight * 9.80665e-3,
                fy_kn_m2,
                fu_kn_m2,
            )
        return elastic_modulus, shear_modulus, poisson_ratio, unit_weight, fy_kn_m2, fu_kn_m2

    def dump(self, model: StructuralModel, thumbnail: str | None = None) -> dict[str, Any]:
        data = {
            "format": FORMAT_V2,
            "analysis_axes": ANALYSIS_AXES,
            "formed_factor_axes": FORMED_FACTOR_AXES,
            "nodes": [asdict(node) for node in model.nodes.values()],
            "node_display_names": model.node_display_names,
            "plate_display_names": model.plate_display_names,
            "members": [asdict(member) for member in model.bars.values()],
            "verification_element_names": model.verification_element_names,
            "verification_element_groups": model.verification_element_groups,
            # "bars" mantém interoperabilidade com leitores antigos.
            "bars": [asdict(member) for member in model.bars.values()],
            "rigid_bars": [asdict(rigid) for rigid in model.rigid_bars.values()],
            "plates": [asdict(plate) for plate in model.plates.values()],
            "axes": {direction: [asdict(axis) for axis in axes] for direction, axes in model.axes.items()},
            "references": [dump_reference(reference) for reference in model.references.values()],
            "materials": {
                name: {"type": model.material_types.get(name, ""), "values": list(values)}
                for name, values in model.materials.items()
            },
            "included_sections": model.sections,
            "actions": [asdict(item) for item in model.actions.values()],
            "action_groups": [asdict(item) for item in model.action_groups.values()],
            "action_group_aliases": model.action_group_aliases,
            "selected_action_group": model.selected_action_group,
            "load_cases": [asdict(item) for item in model.load_cases.values()],
            "load_combinations": [asdict(item) for item in model.load_combinations.values()],
            "combination_groups_initialized": sorted(model.combination_groups_initialized),
            "results": [asdict(item) for item in model.analysis_results],
            "results_model_revision": model.revision if model.analysis_results else None,
            "results_outdated": bool(getattr(model, "_analysis_results_outdated", False)),
            "verification_results": (
                copy.deepcopy(model.verification_results)
                if not getattr(model, "_analysis_results_outdated", False) else {}
            ),
            "scene_views": [
                {
                    "name": name,
                    "hidden_members": sorted(hidden),
                    "hidden_rigid_bars": sorted(model.scene_view_hidden_rigid_bars.get(name, ())),
                    "hidden_plates": sorted(model.scene_view_hidden_plates.get(name, ())),
                }
                for name, hidden in model.scene_views.items()
            ],
            "active_scene_view": model.active_scene_view,
            "scene_visibility": dict(model.scene_visibility),
        }
        if model.import_metadata:
            data["import_metadata"] = copy.deepcopy(model.import_metadata)
        if model.memorial_pdfs and model.memorial_key == model.memorial_input_key():
            data["memorial_pdfs"] = [
                {"pdf": base64.b64encode(pdf).decode("ascii"), "sha256": hashlib.sha256(pdf).hexdigest()}
                for pdf in model.memorial_pdfs
            ]
        if model.detailing_data:
            data["detailing_data"] = copy.deepcopy(model.detailing_data)
        if thumbnail:
            data["thumbnail"] = {"format": "png", "data": thumbnail}
        return data

    @staticmethod
    def thumbnail_from(data: dict[str, Any]) -> str | None:
        value = data.get("thumbnail")
        if not isinstance(value, dict) or value.get("format") != "png":
            return None
        thumbnail = value.get("data")
        return thumbnail if isinstance(thumbnail, str) else None

    def load_into(
        self, model: StructuralModel, data: dict[str, Any],
        *, yield_control: Callable[[], None] | None = None,
        consume: bool = False,
    ) -> None:
        file_format = data.get("format")
        if file_format not in (FORMAT_V1, FORMAT_V2):
            raise ValueError("Arquivo de modelo não reconhecido.")
        if consume and "members" in data:
            data.pop("bars", None)

        candidate = type(model)()
        # Restore saved materials before validating plates that reference them.
        if file_format == FORMAT_V2:
            materials = data.get("materials", {})
            # Keep current catalog defaults when loading older projects, then
            # overlay project-specific edits and custom materials.
            catalog_materials = dict(candidate.materials)
            catalog_types = dict(candidate.material_types)
            loaded_materials = {}
            loaded_types = {}
            for name, item in materials.items():
                # Generic materials are migrated to specified catalog grades.
                if name in {"Aço Estrutural", "Concreto Estrutural"}:
                    continue
                default_values = catalog_materials.get(name, ())
                default_strength = tuple(default_values[4:6]) if len(default_values) >= 6 else (0.0, 0.0)
                loaded_materials[name] = self._material_values(
                    item["values"], default_strength=default_strength,
                )
                loaded_types[name] = item.get("type", catalog_types.get(name, ""))
            candidate.materials = {**catalog_materials, **loaded_materials}
            candidate.material_types = {**catalog_types, **loaded_types}
        legacy_materials = {
            "Madeira Estrutural": ("Madeira", (12000000.0, 750000.0, 0.35, 4.903325, 0.0, 0.0)),
        }
        referenced_materials = {
            item.get("material")
            for collection in (data.get("members", data.get("bars", ())), data.get("plates", ()))
            for item in collection
        }
        migrated_concrete = "Concreto Estrutural" in referenced_materials
        for name in referenced_materials & legacy_materials.keys():
            kind, values = legacy_materials[name]
            candidate.materials.setdefault(name, values)
            if not candidate.material_types.get(name):
                candidate.material_types[name] = kind

        saved_bar_subtractions = tuple(
            (item.get("name"), item.get("detail_subtractions", ()))
            for item in data.get("members", data.get("bars", ()))
            if isinstance(item, dict) and item.get("detail_subtractions")
        )
        saved_plate_subtractions = tuple(
            (item.get("name"), item.get("detail_subtractions", ()))
            for item in data.get("plates", ())
            if isinstance(item, dict) and item.get("detail_subtractions")
        )
        saved_bar_end_cuts = tuple(
            (item.get("name"), item.get("detail_end_cuts", ()))
            for item in data.get("members", data.get("bars", ()))
            if isinstance(item, dict) and item.get("detail_end_cuts")
        )
        for item in data.get("references", ()):
            candidate.add_reference(load_reference(item))
            if yield_control is not None:
                yield_control()
        # Only nearby spatial cells can contain a duplicate. The previous
        # all-pairs scan made opening a model quadratic in its node count.
        tolerance = candidate.coordinate_tolerance
        cell_width = tolerance * 2.0
        neighbors = tuple(product((-1, 0, 1), repeat=3))
        coordinate_cells: dict[tuple[int, ...], dict[str, tuple[float, ...]]] = {}
        for index, item in enumerate(data.get("nodes", [])):
            if yield_control is not None and index % 128 == 0:
                yield_control()
            coordinates = candidate._coordinates(item["x"], item["y"], item["z"])
            support_directions = tuple(
                item.get("support_directions", ("=",) * 6)
            )
            if len(support_directions) != 6 or any(
                direction not in {"-", "=", "+"} for direction in support_directions
            ):
                raise ValueError("Os sentidos das molas do nó são inválidos.")
            node = Node(
                item["name"], *coordinates,
                tuple(bool(value) for value in item.get("supports", (False,) * 6)),
                tuple(float(value) for value in item.get("support_stiffness", (0.0,) * 6)),
                _node_component(item.get("component")),
                support_directions,
            )
            cell = _coordinate_cell(coordinates, cell_width)
            for delta in neighbors:
                nearby = tuple(value + offset for value, offset in zip(cell, delta))
                if any(
                    all(abs(a - b) <= tolerance for a, b in zip(coordinates, other))
                    for other in coordinate_cells.get(nearby, {}).values()
                ):
                    raise DuplicateNodeCoordinatesError("Já existe um nó nessa coordenada.")
            previous = candidate.nodes.get(node.name)
            if previous is not None:
                old_cell = _coordinate_cell((previous.x, previous.y, previous.z), cell_width)
                coordinate_cells[old_cell].pop(node.name)
            coordinate_cells.setdefault(cell, {})[node.name] = coordinates
            candidate.nodes[node.name] = node
            if consume:
                data["nodes"][index] = None

        members = data.get("members", data.get("bars", []))
        member_pairs: set[frozenset[str]] = set()
        for index, item in enumerate(members):
            if yield_control is not None and index % 128 == 0:
                yield_control()
            candidate._validate_member_nodes(
                item["start_node"], item["end_node"], existing_pairs=member_pairs,
            )
            geometry = item.get("section_geometry", ())
            if isinstance(geometry, dict):
                geometry = tuple(geometry.items())
            releases = candidate._member_releases(
                tuple(bool(value) for value in item.get("releases", (False,) * 12))
            )
            raw_rotation_percent = item.get("rotation_flexibility_percent")
            if raw_rotation_percent is None:
                rotation_percent = (0,) * 6
            else:
                rotation_percent = candidate._member_rotation_flexibility_percent(
                    tuple(0 if int(value) >= 100 else int(value) for value in raw_rotation_percent)
                )
            raw_calculation_overrides = dict(item.get("calculation_property_overrides", ()))
            if data.get("formed_factor_axes") != FORMED_FACTOR_AXES:
                # Older projects named the formed-profile values by section axes.
                legacy_names = {
                    "Cbx": "Cby", "Cby": "Cbz",
                    "Cmx": "Cmy", "Cmy": "Cmz",
                }
                legacy_values = {
                    legacy_name: raw_calculation_overrides.pop(legacy_name, None)
                    for legacy_name in legacy_names
                }
                for legacy_name, axis_name in legacy_names.items():
                    value = legacy_values[legacy_name]
                    if value is not None:
                        raw_calculation_overrides[axis_name] = value
            member = Bar(
                item["name"], item["start_node"], item["end_node"],
                item.get("material", "Indefinido"),
                self._material_values(item.get("material_values", (200000000.0, 76900000.0, 0.30, 78.5))),
                item.get("section", ""), item.get("profile", ""),
                tuple((str(key), float(value)) for key, value in geometry),
                rotation=candidate._member_rotation(item.get("rotation", 0)),
                releases=releases,
                color=candidate._member_color(item.get("color", "#6e7781")),
                solid_face_offsets=candidate._member_solid_face_offsets(
                    tuple(float(value) for value in item.get("solid_face_offsets", (0.0, 0.0)))
                ),
                solid_section_offsets=candidate._member_solid_section_offsets(
                    tuple(float(value) for value in item.get("solid_section_offsets", (0.0, 0.0)))
                ),
                solid_face_angles=candidate._member_solid_face_angles(
                    tuple(float(value) for value in item.get("solid_face_angles", (0.0, 0.0, 0.0, 0.0)))
                ),
                section_mirrored=bool(item.get("section_mirrored", False)),
                tension_only=bool(item.get("tension_only", False)),
                rotation_flexibility_percent=rotation_percent,
                calculation_property_overrides=tuple(
                    (str(key), candidate._calculation_property_value(str(key), float(value)))
                    for key, value in raw_calculation_overrides.items()
                ),
            )
            previous = candidate.bars.get(member.name)
            if previous is not None:
                member_pairs.remove(frozenset((previous.start_node, previous.end_node)))
            member_pairs.add(frozenset((member.start_node, member.end_node)))
            if member.material == "Concreto Estrutural":
                member = replace(
                    member, material="Concreto C30",
                    material_values=tuple(candidate.materials["Concreto C30"][:4]),
                )
            candidate.bars[member.name] = member
            if consume:
                members[index] = None

        raw_names = data.get("verification_element_names", {})
        if not isinstance(raw_names, dict) or any(
            not isinstance(name, str) or name not in candidate.bars or not isinstance(value, str)
            for name, value in raw_names.items()
        ):
            raise ValueError("Os nomes dos elementos de verificação são inválidos.")
        candidate.verification_element_names = dict(raw_names)
        raw_groups = data.get("verification_element_groups", [])
        if not isinstance(raw_groups, list):
            raise ValueError("Os grupos de elementos de verificação são inválidos.")
        grouped_names: set[str] = set()
        for group in raw_groups:
            if not isinstance(group, dict):
                raise ValueError("Os grupos de elementos de verificação são inválidos.")
            names, group_name = group.get("members"), group.get("name", "")
            if (not isinstance(names, list) or len(names) < 2 or not isinstance(group_name, str)
                    or any(not isinstance(name, str) or name not in candidate.bars for name in names)
                    or grouped_names.intersection(names)):
                raise ValueError("Os grupos de elementos de verificação são inválidos.")
            grouped_names.update(names)
            candidate.verification_element_groups.append({"members": tuple(names), "name": group_name})

        rigid_pairs: set[frozenset[str]] = set()
        for item in data.get("rigid_bars", ()):
            candidate._validate_rigid_bar_nodes(
                item["start_node"], item["end_node"], existing_pairs=rigid_pairs,
            )
            rigid = RigidBar(item["name"], item["start_node"], item["end_node"])
            if rigid.name != f"{rigid.start_node}-{rigid.end_node}":
                raise ValueError("A identidade da barra rígida deve indicar seus nós.")
            rigid_pairs.add(frozenset((rigid.start_node, rigid.end_node)))
            candidate.rigid_bars[rigid.name] = rigid

        for item in data.get("plates", ()):
            supports = item.get("supports")
            if supports is None:
                contour = item["contour"]
                edges = list(zip(contour, contour[1:] + contour[:1]))
                supports = []
                for kind, members in (("bar", candidate.bars), ("rigid_bar", candidate.rigid_bars)):
                    for name, member in members.items():
                        nodes = [candidate.nodes[member.start_node], candidate.nodes[member.end_node]]
                        points = [(node.x, node.y, node.z) for node in nodes]
                        if any(all(math.dist(p, q) <= 1e-8 for p, q in zip(points, edge))
                               or all(math.dist(p, q) <= 1e-8 for p, q in zip(points, reversed(edge)))
                               for edge in edges):
                            supports.append((kind, name))
            candidate.add_plate(item["contour"], name=item["name"], supports=supports,
                                color=item.get("color", "#b7c6d5"),
                                thickness_mm=item.get("thickness_mm", 100.0),
                                material=("Concreto C30" if item.get("material") == "Concreto Estrutural"
                                          else item.get("material")),
                                positioning_displacement=item.get("positioning_displacement", 0.0),
                                edge_positioning=item.get("edge_positioning", ()),
                                restrictions=item.get("restrictions", (False, False, False)),
                                restriction_stiffness=item.get(
                                    "restriction_stiffness", (0.0, 0.0, 0.0),
                                ),
                                restriction_directions=item.get(
                                    "restriction_directions", ("=", "=", "="),
                                ),
                                edge_connections=item.get("edge_connections", ()),
                                edge_plate_connections=item.get("edge_plate_connections", ()),
                                allow_warped=True)

        raw_node_names = data.get("node_display_names", {})
        if not isinstance(raw_node_names, dict) or any(
            not isinstance(name, str) or name not in candidate.nodes or not isinstance(value, str)
            for name, value in raw_node_names.items()
        ):
            raise ValueError("Os nomes personalizados dos nós são inválidos.")
        candidate.node_display_names = dict(raw_node_names)
        raw_plate_names = data.get("plate_display_names", {})
        if not isinstance(raw_plate_names, dict) or any(
            not isinstance(name, str) or name not in candidate.plates or not isinstance(value, str)
            for name, value in raw_plate_names.items()
        ):
            raise ValueError("Os nomes personalizados das placas são inválidos.")
        candidate.plate_display_names = dict(raw_plate_names)

        for name, cuts in saved_bar_subtractions:
            candidate.update_detail_subtractions("bar", name, cuts)
        for name, cuts in saved_plate_subtractions:
            candidate.update_detail_subtractions("plate", name, cuts)
        for name, cuts in saved_bar_end_cuts:
            candidate.update_detail_end_cuts(
                name,
                tuple(
                    DetailEndCut(
                        str(item["identifier"]), tuple(item["point"]),
                        tuple(item["normal"]), str(item["reference_label"]),
                        tuple(
                            (tuple(plane[0]), tuple(plane[1]))
                            for plane in item.get("planes", ())
                        ),
                    )
                    if isinstance(item, dict) else item
                    for item in cuts
                ),
            )

        candidate.set_reference_axes({
            direction: tuple(
                ReferenceAxis(str(axis["label"]), float(axis["value"]))
                for axis in data.get("axes", {}).get(direction, ())
            )
            for direction in ("X", "Y", "Z")
        })

        if file_format == FORMAT_V2:
            raw_views = data.get("scene_views", [])
            if not isinstance(raw_views, list):
                raise ValueError("As vistas da cena são inválidas.")
            for item in raw_views:
                if not isinstance(item, dict):
                    raise ValueError("As vistas da cena são inválidas.")  # noqa: TRY004
                name = item.get("name")
                hidden = item.get("hidden_members", ())
                hidden_rigid_bars = item.get("hidden_rigid_bars", [])
                hidden_plates = item.get("hidden_plates", [])
                if (
                    not isinstance(name, str) or not name.strip()
                    or not isinstance(hidden, list) or not isinstance(hidden_rigid_bars, list)
                    or not isinstance(hidden_plates, list)
                ):
                    raise ValueError("As vistas da cena são inválidas.")
                if name == "Completo":
                    if hidden or hidden_rigid_bars or hidden_plates:
                        raise ValueError("A vista Completo não pode ocultar elementos.")
                    continue
                if name in candidate.scene_views or any(
                    not isinstance(member, str) or member not in candidate.bars for member in hidden
                ) or any(
                    not isinstance(rigid, str) or rigid not in candidate.rigid_bars
                    for rigid in hidden_rigid_bars
                ) or any(
                    not isinstance(plate, str) or plate not in candidate.plates
                    for plate in hidden_plates
                ):
                    raise ValueError("As vistas da cena são inválidas.")
                candidate.scene_views[name] = set(hidden)
                candidate.scene_view_hidden_rigid_bars[name] = set(hidden_rigid_bars)
                candidate.scene_view_hidden_plates[name] = set(hidden_plates)
            active_view = data.get("active_scene_view", "Completo")
            if active_view not in candidate.scene_views:
                raise ValueError("A vista ativa é inválida.")
            # Abertura de modelo sempre começa na vista completa. Vistas
            # parciais continuam salvas e podem ser selecionadas pelo usuário.
            candidate.active_scene_view = "Completo"
            raw_visibility = data.get("scene_visibility", {})
            if not isinstance(raw_visibility, dict) or any(
                key in SCENE_VISIBILITY_DEFAULTS and not isinstance(value, bool)
                for key, value in raw_visibility.items()
            ):
                raise ValueError("As opções de visibilidade da cena são inválidas.")
            candidate.scene_visibility = dict(SCENE_VISIBILITY_DEFAULTS)
            candidate.scene_visibility.update({
                key: value for key, value in raw_visibility.items()
                if key in SCENE_VISIBILITY_DEFAULTS
            })
            a36_values = candidate.materials.get("ASTM A36")
            if a36_values is not None:
                for member_name, member in tuple(candidate.bars.items()):
                    if member.material == "Aço Estrutural":
                        candidate.bars[member_name] = replace(
                            member, material="ASTM A36", material_values=tuple(a36_values[:4]),
                        )
            candidate.sections = {
                str(kind): [str(section) for section in sections]
                for kind, sections in data.get("included_sections", candidate.sections).items()
            }
            candidate.actions = {
                item["name"]: Action(
                    item["name"], item["kind"], item["target"],
                    tuple(float(value) for value in item.get("components", ())), item["load_case"],
                )
                for item in data.get("actions", ())
            }
            candidate.remove_orphaned_actions()
            candidate.action_groups = {
                item["name"]: ActionGroup(
                    item["name"], tuple(
                        ActionDefinition(action["name"], action["abbreviation"])
                        for action in item.get("actions", ())
                    ),
                )
                for item in data.get("action_groups", ())
            }
            candidate.action_group_aliases = {
                str(template): str(group)
                for template, group in data.get("action_group_aliases", {}).items()
            }
            candidate.selected_action_group = str(data.get("selected_action_group", "PP+AP+AV"))
            candidate.load_cases = {
                item["name"]: LoadCase(item["name"], tuple(item.get("actions", ())))
                for item in data.get("load_cases", ())
            }
            candidate.load_combinations = {
                item["name"]: LoadCombination(
                    item["name"],
                    tuple((str(name), float(factor)) for name, factor in item.get("factors", ())),
                    tuple((str(name), float(factor)) for name, factor in item.get("factors_2", ())),
                    tuple((str(name), float(factor)) for name, factor in item.get("factors_3", ())),
                    None if item.get("active_actions") is None else tuple(
                        str(action) for action in item["active_actions"]
                    ),
                    None if item.get("action_group") is None else str(item["action_group"]),
                    str(item.get("limit_state", "CAR")),
                )
                for item in data.get("load_combinations", ())
            }
            candidate.combination_groups_initialized = {
                str(group) for group in data.get("combination_groups_initialized", ())
            }
            candidate.analysis_results = [
                AnalysisResult(
                    # Older analyses used PyNite's Y-up frame for local
                    # properties. Keep their data, but require a fresh solve.
                    int(item["model_revision"])
                    if data.get("analysis_axes") == ANALYSIS_AXES and not migrated_concrete else -1,
                    item["load_reference"],
                    item.get("node_results", {}) if consume else dict(item.get("node_results", {})),
                    item.get("member_results", {}) if consume else dict(item.get("member_results", {})),
                    item.get("plate_results", {}) if consume else dict(item.get("plate_results", {})),
                )
                for item in data.get("results", ())
            ]

        model.nodes = candidate.nodes
        model.node_display_names = candidate.node_display_names
        model.plate_display_names = candidate.plate_display_names
        model.bars = candidate.bars
        model.verification_element_names = candidate.verification_element_names
        model.verification_element_groups = candidate.verification_element_groups
        model.rigid_bars = candidate.rigid_bars
        model.plates = candidate.plates
        model.axes = candidate.axes
        model.references = candidate.references
        model.materials = candidate.materials
        model.material_types = candidate.material_types
        model.sections = candidate.sections
        model.actions = candidate.actions
        model.action_groups = candidate.action_groups
        model.action_group_aliases = candidate.action_group_aliases
        model.selected_action_group = candidate.selected_action_group
        model.load_cases = candidate.load_cases
        model.load_combinations = candidate.load_combinations
        model.combination_groups_initialized = candidate.combination_groups_initialized
        model.analysis_results = candidate.analysis_results
        stored_verifications = data.get("verification_results", {})
        model.verification_results = (
            copy.deepcopy(stored_verifications)
            if isinstance(stored_verifications, dict) and data.get("analysis_axes") == ANALYSIS_AXES
            and not migrated_concrete else {}
        )
        from osa.verification.tubular_profiles import restore_tube_summary

        for summary in model.verification_results.values():
            if isinstance(summary, dict) and isinstance(summary.get("section_parameters"), dict):
                restore_tube_summary(summary)
        # Older formed-section results included rupture at the connection.
        # Keep the structural analysis and invalidate only those design results.
        for key, summary in tuple(model.verification_results.items()):
            if not isinstance(summary, dict) or summary.get("standard") != "NBR 14762:2010":
                continue
            tension = (summary.get("checks") or {}).get("axial_tension") or {}
            if "Nt_ligacao_kn" in (tension.get("parameters") or {}):
                del model.verification_results[key]
        model._analysis_results_outdated = False
        model.scene_views = candidate.scene_views
        model.scene_view_hidden_rigid_bars = candidate.scene_view_hidden_rigid_bars
        model.scene_view_hidden_plates = candidate.scene_view_hidden_plates
        model.active_scene_view = candidate.active_scene_view
        model.scene_visibility = candidate.scene_visibility
        model.calculation_properties_revision += 1
        model.view_revision += 1
        metadata = data.get("import_metadata", {})
        model.import_metadata = copy.deepcopy(metadata) if isinstance(metadata, dict) else {}
        detailing_data = data.get("detailing_data", {})
        model.detailing_data = (
            copy.deepcopy(detailing_data) if isinstance(detailing_data, dict) else {}
        )
        model.revision += 1
        saved_revision = data.get("results_model_revision")
        if data.get("results_outdated", False):
            model.analysis_results = [replace(result, model_revision=-1) for result in model.analysis_results]
        elif saved_revision is not None:
            model.analysis_results = [
                replace(result, model_revision=model.revision)
                if result.model_revision == saved_revision else result
                for result in model.analysis_results
            ]

        model.memorial_pdfs = self._read_memorial(data.get("memorial_pdfs"))
        model.memorial_key = model.memorial_input_key() if model.memorial_pdfs else None

    @staticmethod
    def _read_memorial(records: object) -> tuple[bytes, ...]:
        """A damaged optional report must never prevent opening the structure."""
        if not isinstance(records, list) or len(records) not in (1, 2):
            return ()
        files = []
        for record in records:
            if not isinstance(record, dict):
                return ()
            try:
                pdf = base64.b64decode(record.get("pdf"), validate=True)
            except (ValueError, TypeError):
                return ()
            if not pdf.startswith(b"%PDF-") or hashlib.sha256(pdf).hexdigest() != record.get("sha256"):
                return ()
            files.append(pdf)
        return tuple(files)
