"""Agregado principal do modelo estrutural."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace

from .drawing_reference import DrawingReference
from .entities import (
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
    Plate,
    ReferenceAxis,
    RigidBar,
)
from .errors import DuplicateMemberError, DuplicateNodeCoordinatesError, EntityNotFoundError
from .node_components import (
    BASE_PLATE_PLANES,
    default_hook_headings,
    node_component_definition,
)


SCENE_VISIBILITY_DEFAULTS = {
    "solid_members_visible": False,
    "nodes_visible": True,
    "node_labels_visible": True,
    "member_labels_visible": True,
    "plate_labels_visible": True,
    "verification_utilization_visible": False,
    "utilization_thermometer_visible": False,
    "verification_bars_grouped": False,
    "local_axes_visible": True,
    "semirigid_links_visible": True,
    "member_releases_visible": True,
    "node_supports_visible": True,
    "node_components_visible": True,
    "grid_visible": True,
    "reference_axes_visible": True,
}


class StructuralModel:
    """Mantém as entidades e garante invariantes em qualquer fluxo de entrada."""

    coordinate_tolerance = 1e-9
    # Maximum displacement when each coordinate rounds by half a millimetre.
    node_rounding_tolerance = math.sqrt(3) * 0.0005

    def __init__(self, *, materials=None, material_types=None, sections=None) -> None:
        self.nodes: dict[str, Node] = {}
        self.node_display_names: dict[str, str] = {}
        self.plate_display_names: dict[str, str] = {}
        self.bars: dict[str, Bar] = {}
        self.verification_element_names: dict[str, str] = {}
        self.verification_element_groups: list[dict[str, object]] = []
        self.rigid_bars: dict[str, RigidBar] = {}
        self.plates: dict[str, Plate] = {}
        self.axes: dict[str, tuple[ReferenceAxis, ...]] = {axis: () for axis in ("X", "Y", "Z")}
        self.references: dict[str, DrawingReference] = {}
        self.materials = {name: tuple(values) for name, values in (materials or {}).items()}
        self.material_types = dict(material_types or {})
        self.sections = {kind: list(items) for kind, items in (sections or {}).items()}
        self.actions: dict[str, Action] = {}
        self.action_groups: dict[str, ActionGroup] = {}
        self.action_group_aliases: dict[str, str] = {}
        self.selected_action_group = "PP+AP+AV"
        self.load_cases: dict[str, LoadCase] = {}
        self.load_combinations: dict[str, LoadCombination] = {}
        self.combination_groups_initialized: set[str] = set()
        self.analysis_results: list[AnalysisResult] = []
        self.verification_results: dict[str, dict[str, object]] = {}
        self.verification_group_revision = 0
        self.calculation_properties_revision = 0
        self._restraint_lengths_cache = None
        # Proveniência e pendências de conversores externos, persistidas no .osa.
        self.import_metadata: dict = {}
        self.detailing_data: dict = {}
        self.memorial_pdfs: tuple[bytes, ...] = ()
        self.memorial_key: tuple | None = None
        self.revision = 0
        self.scene_views: dict[str, set[str]] = {"Completo": set()}
        self.scene_view_hidden_rigid_bars: dict[str, set[str]] = {"Completo": set()}
        self.scene_view_hidden_plates: dict[str, set[str]] = {"Completo": set()}
        self.active_scene_view = "Completo"
        self.view_revision = 0
        self.scene_visibility = dict(SCENE_VISIBILITY_DEFAULTS)

    def memorial_input_key(self, *, ignore_results: bool = False) -> tuple:
        """Track report inputs independently of viewport and sheet navigation."""
        # The editor replaces detailing snapshots as a whole.
        sheets = dict(self.detailing_data.get("sheets") or {})
        sheets.pop("active_sheet", None)
        views = dict(self.detailing_data.get("detail_views") or {})
        views.pop("preferred_view", None)
        return (
            self.revision, self.calculation_properties_revision, self.verification_group_revision,
            () if ignore_results else tuple(map(id, self.analysis_results)),
            () if ignore_results else tuple((k, id(v)) for k, v in self.verification_results.items()),
            self.node_display_names.copy(), self.plate_display_names.copy(),
            self.verification_element_names.copy(),
            tuple({name: frozenset(hidden) for name, hidden in mapping.items()}
                  for mapping in (self.scene_views, self.scene_view_hidden_rigid_bars,
                                  self.scene_view_hidden_plates)),
            sheets, views, self.detailing_data.get("memorial_cover_settings"),
        )

    def set_scene_visibility(self, option: str, visible: bool) -> None:
        """Store a geometry display preference with this model."""
        if option not in SCENE_VISIBILITY_DEFAULTS:
            raise ValueError(f"Opção visual desconhecida: {option}")
        if not isinstance(visible, bool):
            raise ValueError("A visibilidade deve ser booleana.")
        if self.scene_visibility.get(option) == visible:
            return
        self.scene_visibility[option] = visible
        self.view_revision += 1

    @property
    def members(self) -> dict[str, Bar]:
        return self.bars

    def add_plate(
        self, contour, *, name: str | None = None, supports=(), color="#6e7781",
        thickness_mm=100.0, material: str | None = None, positioning_displacement=0.0,
        edge_positioning=(), restrictions=(False, False, False),
        restriction_stiffness=(0.0, 0.0, 0.0),
        restriction_directions=("=", "=", "="),
        allow_warped=False,
        edge_connections=None,
        edge_plate_connections=None,
    ) -> Plate:
        from osa.services.plate_contour import plate_contour

        points = tuple(tuple(point) for point in contour)
        ordered = plate_contour(
            zip(points, points[1:] + points[:1]),
            allow_warped=allow_warped,
        )
        if name is None:
            number = 1
            while f"P{number}" in self.plates:
                number += 1
            name = f"P{number}"
        if not isinstance(name, str) or not name.startswith("P") or not name[1:].isdigit() or int(name[1:]) < 1 or name in self.plates:
            raise ValueError("A identidade da placa é inválida ou duplicada.")
        supports = tuple(tuple(item) for item in supports)
        if any(len(item) != 2 or item[0] not in {"bar", "rigid_bar"}
               or item[1] not in (self.bars if item[0] == "bar" else self.rigid_bars)
               for item in supports) or len(set(supports)) != len(supports):
            raise ValueError("As barras de apoio da placa são inválidas.")
        if not isinstance(color, str) or len(color) != 7 or color[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in color[1:]):
            raise ValueError("A cor da placa é inválida.")
        thickness_mm = float(thickness_mm)
        if not math.isfinite(thickness_mm) or thickness_mm < 0:
            raise ValueError("A espessura da placa deve ser não negativa e finita.")
        if material is None:
            material = (
                "Concreto C30"
                if self.material_types.get("Concreto C30") == "Concreto"
                else next(
                    (candidate for candidate, kind in self.material_types.items() if kind == "Concreto"),
                    "Concreto C30",
                )
            )
        if not isinstance(material, str) or not material.strip():
            raise ValueError("A placa deve possuir um material válido.")
        if material != "Indefinido" and self.material_types and (
            material not in self.materials
            or self.material_types.get(material) not in {"Concreto", "Aço", "Madeira"}
        ):
            raise ValueError("A placa deve usar um material cadastrado de concreto, aço ou madeira.")
        positioning_displacement = float(positioning_displacement)
        if not math.isfinite(positioning_displacement):
            raise ValueError("O deslocamento de posicionamento deve ser finito.")
        edge_positioning = self._validated_plate_edge_positioning(edge_positioning, supports, len(ordered))
        restrictions = self._validated_plate_restrictions(restrictions)
        restriction_stiffness = self._validated_plate_restriction_stiffness(
            restriction_stiffness,
        )
        restriction_directions = self._validated_plate_restriction_directions(
            restriction_directions,
        )
        new_nodes: dict[str, Node] = {}
        vertex_nodes = []
        next_node_index = 1
        for point in ordered:
            existing_name = next(
                (
                    node.name for node in self.nodes.values()
                    if math.dist(point, (node.x, node.y, node.z)) <= self.coordinate_tolerance
                ),
                None,
            )
            if existing_name is None:
                existing_name = next(
                    (
                        node.name for node in new_nodes.values()
                        if math.dist(point, (node.x, node.y, node.z)) <= self.coordinate_tolerance
                    ),
                    None,
                )
            if existing_name is None:
                while f"N{next_node_index}" in self.nodes or f"N{next_node_index}" in new_nodes:
                    next_node_index += 1
                existing_name = f"N{next_node_index}"
                next_node_index += 1
                coordinates = self._coordinates(*point)
                new_nodes[existing_name] = Node(existing_name, *coordinates)
            vertex_nodes.append(existing_name)
        plate = Plate(
            name=name, contour=ordered, supports=supports, color=color.lower(),
            thickness_mm=thickness_mm, material=material,
            positioning_displacement=positioning_displacement,
            edge_positioning=edge_positioning,
            restrictions=restrictions,
            restriction_stiffness=restriction_stiffness,
            restriction_directions=restriction_directions,
            vertex_nodes=tuple(vertex_nodes),
            edge_connections=self._validated_plate_edge_connections(
                tuple((index, "supported") for index in range(len(ordered)))
                if edge_connections is None else edge_connections,
                len(ordered),
            ),
            edge_plate_connections=self._validated_plate_edge_connections(
                tuple((index, "supported") for index in range(len(ordered)))
                if edge_plate_connections is None else edge_plate_connections,
                len(ordered),
            ),
        )
        self.nodes.update(new_nodes)
        self.plates[name] = plate
        self._sync_neighbor_plate_connections(name, plate.edge_plate_connections)
        self._touch()
        return plate

    def update_plate(
        self, name: str, *, color=None, thickness_mm=None, material=None,
        positioning_displacement=None, edge_positioning=None,
        restrictions=None, restriction_stiffness=None,
        restriction_directions=None,
        edge_connections=None,
        edge_plate_connections=None,
    ) -> None:
        plate = self.plates[name]
        if color is None:
            color = plate.color
        if not isinstance(color, str) or len(color) != 7 or color[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in color[1:]):
            raise ValueError("A cor da placa é inválida.")
        thickness = plate.thickness_mm if thickness_mm is None else float(thickness_mm)
        if not math.isfinite(thickness) or thickness < 0:
            raise ValueError("A espessura da placa deve ser não negativa e finita.")
        material = plate.material if material is None else str(material).strip()
        if not material:
            raise ValueError("A placa deve possuir um material válido.")
        if material != "Indefinido" and self.material_types and (
            material not in self.materials
            or self.material_types.get(material) not in {"Concreto", "Aço", "Madeira"}
        ):
            raise ValueError("A placa deve usar um material cadastrado de concreto, aço ou madeira.")
        displacement = (
            plate.positioning_displacement if positioning_displacement is None
            else float(positioning_displacement)
        )
        if not math.isfinite(displacement):
            raise ValueError("O deslocamento de posicionamento deve ser finito.")
        edges = (
            plate.edge_positioning if edge_positioning is None
            else self._validated_plate_edge_positioning(edge_positioning, plate.supports, len(plate.contour))
        )
        restrictions = (
            plate.restrictions if restrictions is None
            else self._validated_plate_restrictions(restrictions)
        )
        restriction_stiffness = (
            plate.restriction_stiffness if restriction_stiffness is None
            else self._validated_plate_restriction_stiffness(restriction_stiffness)
        )
        restriction_directions = (
            plate.restriction_directions if restriction_directions is None
            else self._validated_plate_restriction_directions(restriction_directions)
        )
        updated = replace(
            plate, color=color.lower(), thickness_mm=thickness, material=material,
            positioning_displacement=displacement, edge_positioning=edges,
            restrictions=restrictions, restriction_stiffness=restriction_stiffness,
            restriction_directions=restriction_directions,
            edge_connections=(plate.edge_connections if edge_connections is None else
                              self._validated_plate_edge_connections(edge_connections, len(plate.contour))),
            edge_plate_connections=(plate.edge_plate_connections if edge_plate_connections is None else
                                    self._validated_plate_edge_connections(edge_plate_connections, len(plate.contour))),
        )
        if updated != plate:
            self.plates[name] = updated
            if edge_plate_connections is not None:
                previous = dict(plate.edge_plate_connections)
                self._sync_neighbor_plate_connections(name, (
                    (edge, state) for edge, state in updated.edge_plate_connections
                    if state != previous.get(edge, "fixed")
                ))
            self._touch()

    def _sync_neighbor_plate_connections(self, name, connections):
        for edge, state in connections:
            for other_name, other_edge in self.plate_edge_plates(name, edge):
                other = self.plates[other_name]
                values = dict(other.edge_plate_connections)
                values[other_edge] = state
                self.plates[other_name] = replace(other, edge_plate_connections=tuple(sorted(values.items())))

    @staticmethod
    def _validated_plate_edge_connections(values, edge_count):
        result = []
        for item in values:
            if len(item) != 2:
                raise ValueError("Vinculação de aresta inválida.")
            index, state = item
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < edge_count:
                raise ValueError("Índice de aresta inválido.")
            if state not in {"free", "supported", "fixed"} or any(i == index for i, _ in result):
                raise ValueError("Vinculação de aresta inválida ou duplicada.")
            result.append((index, state))
        return tuple(sorted(result))

    @staticmethod
    def _validated_plate_restrictions(values):
        values = tuple(values)
        if len(values) != 3:
            raise ValueError("Informe as restrições da placa para Dx, Dy e Dz.")
        if any(not isinstance(value, bool) for value in values):
            raise ValueError("As restrições Dx, Dy e Dz devem ser verdadeiras ou falsas.")
        return values

    @staticmethod
    def _validated_plate_restriction_stiffness(values):
        values = tuple(float(value) for value in values)
        if len(values) != 3 or any(not math.isfinite(value) or value < 0.0 for value in values):
            raise ValueError(
                "As rigidezes de mola distribuídas de Dx, Dy e Dz devem ser não negativas e finitas."
            )
        return values

    @staticmethod
    def _validated_plate_restriction_directions(values):
        values = tuple(values)
        if len(values) != 3 or any(value not in {"-", "=", "+"} for value in values):
            raise ValueError("O sentido das molas Dx, Dy e Dz deve ser -, = ou +.")
        return values

    @staticmethod
    def _validated_plate_edge_positioning(values, supports, edge_count):
        valid_names = {name for _kind, name in supports} | {
            f"Aresta {index + 1}" for index in range(edge_count)
        }
        normalized = []
        seen = set()
        for item in values:
            if len(item) != 3:
                raise ValueError("Cada aresta deve ter nome, deslocamento e inclinação.")
            edge_name, displacement, angle = item
            if not isinstance(edge_name, str) or edge_name not in valid_names or edge_name in seen:
                raise ValueError("A identificação da aresta da placa é inválida.")
            displacement, angle = float(displacement), float(angle)
            if not math.isfinite(displacement) or not math.isfinite(angle):
                raise ValueError("Os parâmetros da aresta devem ser finitos.")
            seen.add(edge_name)
            normalized.append((edge_name, displacement, angle))
        return tuple(normalized)

    def _validated_detail_subtractions(self, target_kind, target_name, values):
        elements = {"bar": self.bars, "plate": self.plates}
        targets = elements.get(target_kind)
        if targets is None or target_name not in targets:
            raise ValueError("O elemento que receberá a subtração não existe.")
        normalized = []
        seen = set()
        for item in values:
            if len(item) != 2:
                raise ValueError("Cada subtração deve identificar um elemento.")
            cutter_kind, cutter_name = item
            cutters = elements.get(cutter_kind)
            if cutters is None or cutter_name not in cutters:
                raise ValueError("O elemento de referência da subtração não existe.")
            if (cutter_kind, cutter_name) == (target_kind, target_name):
                raise ValueError("Um elemento não pode ser subtraído de si mesmo.")
            pair = cutter_kind, cutter_name
            if pair in seen:
                raise ValueError("Esse elemento já foi usado para subtrair o alvo.")
            seen.add(pair)
            normalized.append(pair)
        return tuple(normalized)

    def update_detail_subtractions(
        self, target_kind: str, target_name: str, cutters,
    ) -> None:
        normalized = self._validated_detail_subtractions(
            target_kind, target_name, cutters,
        )
        elements = self.bars if target_kind == "bar" else self.plates
        element = elements[target_name]
        if element.detail_subtractions == normalized:
            return
        elements[target_name] = replace(element, detail_subtractions=normalized)
        self._touch()

    def add_detail_subtraction(
        self, target_kind: str, target_name: str, cutter_kind: str, cutter_name: str,
    ) -> None:
        elements = self.bars if target_kind == "bar" else self.plates if target_kind == "plate" else None
        if elements is None or target_name not in elements:
            raise ValueError("O elemento que receberá a subtração não existe.")
        current = elements[target_name].detail_subtractions
        self.update_detail_subtractions(
            target_kind, target_name, (*current, (cutter_kind, cutter_name)),
        )

    @staticmethod
    def _validated_detail_end_cuts(values) -> tuple[DetailEndCut, ...]:
        normalized = []
        identifiers = set()
        for item in values:
            try:
                cut = item if isinstance(item, DetailEndCut) else DetailEndCut(**item)
                point = tuple(float(value) for value in cut.point)
                normal = tuple(float(value) for value in cut.normal)
                planes = tuple(
                    (tuple(float(value) for value in plane_point),
                     tuple(float(value) for value in plane_normal))
                    for plane_point, plane_normal in cut.planes
                )
            except (TypeError, ValueError, KeyError) as error:
                raise ValueError("A configuração do corte de extremidade é inválida.") from error
            if (
                len(point) != 3 or len(normal) != 3
                or not all(math.isfinite(value) for value in (*point, *normal))
                or math.sqrt(sum(value * value for value in normal)) <= 1e-12
                or not isinstance(cut.identifier, str) or not cut.identifier
                or cut.identifier in identifiers
                or not isinstance(cut.reference_label, str) or not cut.reference_label
                or any(
                    len(plane_point) != 3 or len(plane_normal) != 3
                    or not all(math.isfinite(value) for value in (*plane_point, *plane_normal))
                    or math.sqrt(sum(value * value for value in plane_normal)) <= 1e-12
                    for plane_point, plane_normal in planes
                )
            ):
                raise ValueError("A configuração do corte de extremidade é inválida.")
            magnitude = math.sqrt(sum(value * value for value in normal))
            identifiers.add(cut.identifier)
            normalized_planes = tuple(
                (plane_point, tuple(
                    value / math.sqrt(sum(component * component for component in plane_normal))
                    for value in plane_normal
                ))
                for plane_point, plane_normal in planes
            )
            normalized.append(DetailEndCut(
                cut.identifier, point, tuple(value / magnitude for value in normal),
                cut.reference_label, normalized_planes,
            ))
        return tuple(normalized)

    def update_detail_end_cuts(self, member_name: str, values) -> None:
        member = self.bars.get(member_name)
        if member is None:
            raise ValueError("A barra que receberá o corte não existe.")
        normalized = self._validated_detail_end_cuts(values)
        if member.detail_end_cuts == normalized:
            return
        self.bars[member_name] = replace(member, detail_end_cuts=normalized)
        self._touch()

    def add_detail_end_cut(
        self, member_name: str, identifier: str, point, normal, reference_label: str,
        planes=(),
    ) -> None:
        member = self.bars.get(member_name)
        if member is None:
            raise ValueError("A barra que receberá o corte não existe.")
        self.update_detail_end_cuts(member_name, (*member.detail_end_cuts, DetailEndCut(
            identifier, tuple(point), tuple(normal), reference_label, tuple(planes),
        )))

    def _remove_detail_subtraction_references(self, removed_kind: str, removed_name: str) -> None:
        removed = (removed_kind, removed_name)
        for elements in (self.bars, self.plates):
            for name, element in tuple(elements.items()):
                if removed in element.detail_subtractions:
                    elements[name] = replace(
                        element,
                        detail_subtractions=tuple(
                            cutter for cutter in element.detail_subtractions
                            if cutter != removed
                        ),
                    )

    def remove_plate(self, name: str) -> None:
        if name not in self.plates:
            raise ValueError("Placa não encontrada.")
        vertex_nodes = self.plates[name].vertex_nodes
        del self.plates[name]
        for hidden in self.scene_view_hidden_plates.values():
            hidden.discard(name)
        self.plate_display_names.pop(name, None)
        self._remove_detail_subtraction_references("plate", name)
        for action_name, action in tuple(self.actions.items()):
            if action.target == name:
                del self.actions[action_name]
        self._delete_orphan_nodes(vertex_nodes)
        self._touch()

    def split_plate(
        self, name: str, first_point, second_point, *, tolerance: float = 0.002,
    ) -> tuple[Plate, Plate]:
        """Split a plate by a chord between two points on its boundary."""
        from osa.services.plate_operations import split_plate_contour

        source = self.plates.get(name)
        if source is None:
            raise EntityNotFoundError(f"Placa '{name}' não encontrada.")
        first_contour, second_contour = split_plate_contour(
            source.contour, first_point, second_point, tolerance=tolerance,
        )
        candidate = StructuralModel(
            materials=self.materials, material_types=self.material_types, sections=self.sections,
        )
        candidate.nodes = self.nodes.copy()
        candidate.bars = self.bars.copy()
        candidate.rigid_bars = self.rigid_bars.copy()
        candidate.plates = self.plates.copy()
        candidate.plates.pop(name)
        candidate.actions = self.actions.copy()
        candidate.node_display_names = self.node_display_names.copy()
        candidate.plate_display_names = self.plate_display_names.copy()
        candidate.plate_display_names.pop(name, None)
        if name in self.plate_display_names:
            candidate.plate_display_names[name] = self.plate_display_names[name]
        candidate.import_metadata = self.import_metadata.copy()
        candidate.scene_views = {key: set(value) for key, value in self.scene_views.items()}
        candidate.scene_view_hidden_plates = {
            key: set(value) for key, value in self.scene_view_hidden_plates.items()
        }

        def child_supports(contour):
            retained = []
            edges = tuple(zip(contour, (*contour[1:], contour[0])))
            for kind, support_name in source.supports:
                element = (self.bars if kind == "bar" else self.rigid_bars)[support_name]
                start_node = self.nodes[element.start_node]
                end_node = self.nodes[element.end_node]
                start = (start_node.x, start_node.y, start_node.z)
                end = (end_node.x, end_node.y, end_node.z)
                if any(
                    self._points_on_same_segment(edge_start, edge_end, start, end, tolerance)
                    for edge_start, edge_end in edges
                ):
                    retained.append((kind, support_name))
            return tuple(retained)

        plate_properties = {
            "color": source.color,
            "thickness_mm": source.thickness_mm,
            "material": source.material,
            "positioning_displacement": source.positioning_displacement,
            "restrictions": source.restrictions,
            "restriction_stiffness": source.restriction_stiffness,
            "restriction_directions": source.restriction_directions,
        }
        first_plate = candidate.add_plate(
            first_contour, name=name, supports=child_supports(first_contour),
            edge_connections=self._remap_plate_edge_connections((source,), first_contour),
            edge_plate_connections=self._remap_plate_edge_connections(
                (source,), first_contour, attribute="edge_plate_connections"),
            edge_positioning=tuple(
                item for item in source.edge_positioning
                if item[0] in {support_name for _kind, support_name in child_supports(first_contour)}
            ),
            **plate_properties,
        )
        first_plate = replace(first_plate, detail_subtractions=source.detail_subtractions)
        candidate.plates[name] = first_plate
        second_supports = child_supports(second_contour)
        second_plate = candidate.add_plate(
            second_contour, supports=second_supports,
            edge_connections=self._remap_plate_edge_connections((source,), second_contour),
            edge_plate_connections=self._remap_plate_edge_connections(
                (source,), second_contour, attribute="edge_plate_connections"),
            edge_positioning=tuple(
                item for item in source.edge_positioning
                if item[0] in {support_name for _kind, support_name in second_supports}
            ),
            **plate_properties,
        )
        second_plate = replace(second_plate, detail_subtractions=source.detail_subtractions)
        candidate.plates[second_plate.name] = second_plate
        for hidden in candidate.scene_view_hidden_plates.values():
            if name in hidden:
                hidden.add(second_plate.name)

        plate_actions = tuple(
            action for action in self.actions.values() if action.target == name
        )
        for action in plate_actions:
            candidate.actions.pop(action.name, None)
            routes: list[tuple[str, int | None]] = []
            if action.kind.startswith("plate_edge_"):
                try:
                    old_edge_index = int(action.kind.rsplit(":", 1)[1])
                except (IndexError, ValueError):
                    old_edge_index = -1
                if 0 <= old_edge_index < len(source.contour):
                    old_start = source.contour[old_edge_index]
                    old_end = source.contour[(old_edge_index + 1) % len(source.contour)]
                    for plate in (first_plate, second_plate):
                        for edge_index, (start, end) in enumerate(zip(
                            plate.contour, (*plate.contour[1:], plate.contour[0]),
                        )):
                            if (
                                self._points_on_same_segment(start, end, old_start, old_end, tolerance)
                            ):
                                routes.append((plate.name, edge_index))
            else:
                routes.extend(((first_plate.name, None), (second_plate.name, None)))
            for route_index, (target, edge_index) in enumerate(routes):
                kind = action.kind
                if edge_index is not None:
                    kind = f"{kind.rsplit(':', 1)[0]}:{edge_index}"
                action_name = action.name if route_index == 0 else f"{action.name} ({target})"
                suffix = 2
                base_name = action_name
                while action_name in candidate.actions:
                    action_name = f"{base_name}, {suffix}"
                    suffix += 1
                candidate.actions[action_name] = replace(
                    action, name=action_name, target=target, kind=kind,
                )

        self.nodes.clear()
        self.nodes.update(candidate.nodes)
        self.plates.clear()
        self.plates.update(candidate.plates)
        self.scene_view_hidden_plates = candidate.scene_view_hidden_plates
        self.actions.clear()
        self.actions.update(candidate.actions)
        self.plate_display_names.clear()
        self.plate_display_names.update(candidate.plate_display_names)
        self._touch()
        return self.plates[name], self.plates[second_plate.name]

    @staticmethod
    def _points_on_same_segment(first_start, first_end, second_start, second_end, tolerance) -> bool:
        from osa.services.plate_operations import _project_to_edge

        return all(
            _project_to_edge(point, second_start, second_end)[2] <= tolerance
            for point in (first_start, first_end)
        )

    def join_plates(self, first_name: str, second_name: str) -> Plate:
        """Merge two coplanar plates that share complete boundary edges."""
        from osa.services.plate_operations import merge_plate_contours

        if first_name == second_name:
            raise ValueError("Selecione duas placas diferentes para unir.")
        first = self.plates.get(first_name)
        second = self.plates.get(second_name)
        if first is None or second is None:
            raise EntityNotFoundError("Uma das placas selecionadas não foi encontrada.")
        structural_properties = (
            "thickness_mm", "material", "positioning_displacement", "restrictions",
            "restriction_stiffness", "restriction_directions",
        )
        if any(getattr(first, key) != getattr(second, key) for key in structural_properties):
            raise ValueError("As placas precisam ter os mesmos parâmetros estruturais para serem unidas.")
        merged_contour, shared_edges = merge_plate_contours(first.contour, second.contour)
        shared_supports = set()
        for kind, support_name in set((*first.supports, *second.supports)):
            element = (self.bars if kind == "bar" else self.rigid_bars).get(support_name)
            if element is None:
                continue
            a = self.nodes[element.start_node]
            b = self.nodes[element.end_node]
            endpoints = ((a.x, a.y, a.z), (b.x, b.y, b.z))
            if all(
                any(self._points_on_same_segment(point, point, start, end, 1e-8) for start, end in shared_edges)
                for point in endpoints
            ):
                shared_supports.add((kind, support_name))
        supports = tuple(dict.fromkeys(
            support for support in (*first.supports, *second.supports)
            if support not in shared_supports
        ))
        edge_values = {}
        for edge_name, displacement, angle in (*first.edge_positioning, *second.edge_positioning):
            value = displacement, angle
            if edge_name in edge_values and edge_values[edge_name] != value:
                raise ValueError("As placas têm posicionamentos de borda diferentes.")
            edge_values[edge_name] = value
        edge_positioning = tuple(
            (name, *value) for name, value in edge_values.items()
            if ("bar", name) in supports or ("rigid_bar", name) in supports
        )

        first_surface_actions = sorted(
            (action.kind, action.components, action.load_case)
            for action in self.actions.values()
            if action.target == first_name and action.kind.startswith("plate_surface_pressure")
        )
        second_surface_actions = sorted(
            (action.kind, action.components, action.load_case)
            for action in self.actions.values()
            if action.target == second_name and action.kind.startswith("plate_surface_pressure")
        )
        if first_surface_actions != second_surface_actions:
            raise ValueError("As placas precisam ter as mesmas ações de superfície para serem unidas.")

        candidate = StructuralModel(
            materials=self.materials, material_types=self.material_types, sections=self.sections,
        )
        candidate.nodes = self.nodes.copy()
        candidate.bars = self.bars.copy()
        candidate.rigid_bars = self.rigid_bars.copy()
        candidate.plates = self.plates.copy()
        candidate.plates.pop(first_name)
        candidate.plates.pop(second_name)
        candidate.actions = self.actions.copy()
        candidate.plate_display_names = self.plate_display_names.copy()
        first_display_name = candidate.plate_display_names.get(first_name)
        candidate.plate_display_names.pop(second_name, None)
        candidate.plate_display_names.pop(first_name, None)
        if first_display_name is not None:
            candidate.plate_display_names[first_name] = first_display_name

        merged = candidate.add_plate(
            merged_contour,
            edge_connections=self._remap_plate_edge_connections((first, second), merged_contour),
            edge_plate_connections=self._remap_plate_edge_connections(
                (first, second), merged_contour, attribute="edge_plate_connections"),
            name=first_name,
            supports=supports,
            color=first.color,
            thickness_mm=first.thickness_mm,
            material=first.material,
            positioning_displacement=first.positioning_displacement,
            edge_positioning=edge_positioning,
            restrictions=first.restrictions,
            restriction_stiffness=first.restriction_stiffness,
            restriction_directions=first.restriction_directions,
        )
        merged = replace(
            merged,
            detail_subtractions=tuple(dict.fromkeys(
                cutter for cutter in (*first.detail_subtractions, *second.detail_subtractions)
                if cutter != ("plate", second_name) and cutter != ("plate", first_name)
            )),
        )
        candidate.plates[first_name] = merged
        candidate._delete_orphan_nodes((*first.vertex_nodes, *second.vertex_nodes))

        contour_edges = tuple(zip(merged.contour, (*merged.contour[1:], merged.contour[0])))
        for action_name, action in tuple(candidate.actions.items()):
            if action.target not in {first_name, second_name}:
                continue
            candidate.actions.pop(action_name, None)
            if action.target == second_name and action.kind.startswith("plate_surface_pressure"):
                continue
            routed_kinds = [action.kind]
            if action.kind.startswith("plate_edge_"):
                try:
                    old_index = int(action.kind.rsplit(":", 1)[1])
                except (IndexError, ValueError):
                    continue
                source = first if action.target == first_name else second
                if not 0 <= old_index < len(source.contour):
                    continue
                old_start = source.contour[old_index]
                old_end = source.contour[(old_index + 1) % len(source.contour)]
                edge_indices = [
                    index for index, (start, end) in enumerate(contour_edges)
                    if self._points_on_same_segment(start, end, old_start, old_end, 1e-8)
                ]
                if not edge_indices:
                    continue
                routed_kinds = [
                    f"{action.kind.rsplit(':', 1)[0]}:{edge_index}"
                    for edge_index in edge_indices
                ]
            for route_index, kind in enumerate(routed_kinds):
                routed_name = action_name if route_index == 0 else f"{action_name} ({first_name} borda {route_index + 1})"
                suffix = 2
                base_name = routed_name
                while routed_name in candidate.actions:
                    routed_name = f"{base_name}, {suffix}"
                    suffix += 1
                candidate.actions[routed_name] = replace(
                    action, name=routed_name, target=first_name, kind=kind,
                )

        for plate in tuple(candidate.plates.values()):
            if plate.name == first_name or ("plate", second_name) not in plate.detail_subtractions:
                continue
            candidate.plates[plate.name] = replace(
                plate,
                detail_subtractions=tuple(dict.fromkeys(
                    ("plate", first_name) if cutter == ("plate", second_name) else cutter
                    for cutter in plate.detail_subtractions
                    if cutter != ("plate", plate.name)
                )),
            )

        self.nodes.clear()
        self.nodes.update(candidate.nodes)
        self.plates.clear()
        self.plates.update(candidate.plates)
        for hidden in self.scene_view_hidden_plates.values():
            was_hidden = first_name in hidden and second_name in hidden
            hidden.difference_update((first_name, second_name))
            if was_hidden:
                hidden.add(first_name)
        self.actions.clear()
        self.actions.update(candidate.actions)
        self.plate_display_names.clear()
        self.plate_display_names.update(candidate.plate_display_names)
        self._touch()
        return self.plates[first_name]

    def _remap_plate_edge_connections(self, plates, contour, *, attribute="edge_connections"):
        result = []
        for index, start in enumerate(contour):
            end = contour[(index + 1) % len(contour)]
            states = set()
            for plate in plates:
                values = dict(getattr(plate, attribute))
                for old_index, old_start in enumerate(plate.contour):
                    old_end = plate.contour[(old_index + 1) % len(plate.contour)]
                    if self._plate_contours_share_edge((start, end), (old_start, old_end)):
                        states.add(values.get(old_index, "fixed"))
            if len(states) > 1:
                raise ValueError("Não é possível unir arestas com vinculações diferentes.")
            if states and states != {"fixed"}:
                result.append((index, next(iter(states))))
        return tuple(result)

    def plate_edge_plates(self, name: str, edge_index: int) -> tuple[tuple[str, int], ...]:
        """Find neighboring plate edges with a nonzero analytical overlap."""
        plate = self.plates[name]
        edge = (plate.contour[edge_index], plate.contour[(edge_index + 1) % len(plate.contour)])
        return tuple(
            (other.name, index)
            for other in self.plates.values() if other.name != name
            for index, start in enumerate(other.contour)
            if self._plate_contours_share_edge(edge, (start, other.contour[(index + 1) % len(other.contour)]))
        )

    def plate_edge_bars(self, name: str, edge_index: int, *, include_rigid=False) -> tuple[str, ...]:
        """Find bars overlapping the analytical plate edge by a nonzero length."""
        plate = self.plates[name]
        start = plate.contour[edge_index]
        end = plate.contour[(edge_index + 1) % len(plate.contour)]
        vector = tuple(b - a for a, b in zip(start, end))
        length2 = sum(value * value for value in vector)
        tolerance = 1e-7
        if length2 <= tolerance ** 2:
            return ()
        matches = []
        members = (*self.bars.values(), *self.rigid_bars.values()) if include_rigid else self.bars.values()
        for bar in members:
            fractions = []
            for node_name in (bar.start_node, bar.end_node):
                node = self.nodes[node_name]
                point = (node.x, node.y, node.z)
                fraction = sum((p - a) * v for p, a, v in zip(point, start, vector)) / length2
                projected = tuple(a + fraction * v for a, v in zip(start, vector))
                if math.dist(point, projected) > tolerance:
                    break
                fractions.append(fraction)
            if len(fractions) == 2:
                overlap = min(1.0, max(fractions)) - max(0.0, min(fractions))
                if overlap * math.sqrt(length2) > tolerance:
                    matches.append(bar.name)
        return tuple(matches)

    def related_plates(self, name: str) -> tuple[str, ...]:
        """Return plates that share a boundary edge or boundary bar with a plate."""
        if name not in self.plates:
            raise EntityNotFoundError(f"Placa '{name}' não encontrada.")
        plate = self.plates[name]
        support_set = set(plate.supports)
        related = []
        for other_name, other in self.plates.items():
            if other_name == name:
                continue
            if support_set.intersection(other.supports) or self._plate_contours_share_edge(
                plate.contour, other.contour,
            ):
                related.append(other_name)
        return tuple(related)

    @staticmethod
    def _plate_contours_share_edge(first, second, tolerance=1e-8) -> bool:
        def edges(contour):
            return zip(contour, (*contour[1:], contour[0]))

        def overlap_length(a0, a1, b0, b1):
            axis = tuple(a1[index] - a0[index] for index in range(3))
            other = tuple(b1[index] - b0[index] for index in range(3))
            length = math.sqrt(sum(value * value for value in axis))
            other_length = math.sqrt(sum(value * value for value in other))
            if length <= tolerance or other_length <= tolerance:
                return 0.0

            cross = (
                axis[1] * other[2] - axis[2] * other[1],
                axis[2] * other[0] - axis[0] * other[2],
                axis[0] * other[1] - axis[1] * other[0],
            )
            if math.sqrt(sum(value * value for value in cross)) > tolerance * length * other_length:
                return 0.0

            offset = tuple(b0[index] - a0[index] for index in range(3))
            distance_cross = (
                offset[1] * axis[2] - offset[2] * axis[1],
                offset[2] * axis[0] - offset[0] * axis[2],
                offset[0] * axis[1] - offset[1] * axis[0],
            )
            if math.sqrt(sum(value * value for value in distance_cross)) / length > tolerance:
                return 0.0

            unit = tuple(value / length for value in axis)
            projections = (
                sum(offset[index] * unit[index] for index in range(3)),
                sum((b1[index] - a0[index]) * unit[index] for index in range(3)),
            )
            return min(max(projections), length) - max(min(projections), 0.0)

        return any(
            overlap_length(a0, a1, b0, b1) > tolerance
            for a0, a1 in edges(first)
            for b0, b1 in edges(second)
        )

    def _touch(self) -> None:
        self.revision += 1
        for name, plate in tuple(self.plates.items()):
            supports = tuple((kind, bar) for kind, bar in plate.supports
                             if bar in (self.bars if kind == "bar" else self.rigid_bars))
            if supports != plate.supports:
                self.plates[name] = replace(plate, supports=supports)
        if not getattr(self, "_preserve_analysis_on_touch", False):
            self.analysis_results.clear()
            self._analysis_results_outdated = False
            self.verification_results.clear()
        self._restraint_lengths_cache = None
        self.verification_element_names = {
            name: value for name, value in self.verification_element_names.items() if name in self.bars
        }
        self.node_display_names = {
            name: value for name, value in self.node_display_names.items() if name in self.nodes
        }
        self.plate_display_names = {
            name: value for name, value in self.plate_display_names.items() if name in self.plates
        }
        self.verification_element_groups = [
            group for group in self.verification_element_groups
            if all(name in self.bars for name in group["members"])
        ]
        for hidden in self.scene_views.values():
            hidden.intersection_update(self.bars)
        for hidden in self.scene_view_hidden_rigid_bars.values():
            hidden.intersection_update(self.rigid_bars)
        for hidden in self.scene_view_hidden_plates.values():
            hidden.intersection_update(self.plates)

    def add_scene_view(self, name: str) -> None:
        name = name.strip()
        if not name or name in self.scene_views:
            raise ValueError("Informe um nome de vista único.")
        self.scene_views[name] = set()
        self.scene_view_hidden_rigid_bars[name] = set()
        self.scene_view_hidden_plates[name] = set()
        self.active_scene_view = name
        self.view_revision += 1

    def add_reference(self, reference: DrawingReference) -> None:
        if reference.id in self.references:
            raise ValueError("A referência já está no projeto.")
        self.references[reference.id] = reference
        self.view_revision += 1

    def update_reference(self, reference_id: str, *, origin=None, plane=None, visible=None) -> None:
        current = self.references[reference_id]
        updated = replace(
            current,
            origin=current.origin if origin is None else self._coordinates(*origin),
            plane=current.plane if plane is None else plane,
            visible=current.visible if visible is None else bool(visible),
        )
        if updated != current:
            self.references[reference_id] = updated
            self.view_revision += 1

    def remove_reference(self, reference_id: str) -> None:
        if reference_id in self.references:
            del self.references[reference_id]
            self.view_revision += 1

    def remove_scene_view(self, name: str) -> None:
        if name == "Completo" or name not in self.scene_views:
            return
        del self.scene_views[name]
        self.scene_view_hidden_rigid_bars.pop(name, None)
        self.scene_view_hidden_plates.pop(name, None)
        if self.active_scene_view == name:
            self.active_scene_view = "Completo"
        self.view_revision += 1

    def rename_scene_view(self, old_name: str, new_name: str) -> None:
        new_name = new_name.strip()
        if old_name == "Completo" or old_name not in self.scene_views:
            return
        if not new_name or (new_name != old_name and new_name in self.scene_views):
            raise ValueError("Informe um nome de vista único.")
        if new_name == old_name:
            return
        self.scene_views = {
            (new_name if name == old_name else name): hidden
            for name, hidden in self.scene_views.items()
        }
        self.scene_view_hidden_rigid_bars = {
            (new_name if name == old_name else name): hidden
            for name, hidden in self.scene_view_hidden_rigid_bars.items()
        }
        self.scene_view_hidden_plates = {
            (new_name if name == old_name else name): hidden
            for name, hidden in self.scene_view_hidden_plates.items()
        }
        if self.active_scene_view == old_name:
            self.active_scene_view = new_name
        self.view_revision += 1

    def select_scene_view(self, name: str) -> None:
        if name not in self.scene_views or name == self.active_scene_view:
            return
        self.active_scene_view = name
        self.view_revision += 1

    def set_scene_members_hidden(self, names: set[str], hidden: bool) -> None:
        if self.active_scene_view == "Completo":
            return
        current = self.scene_views[self.active_scene_view]
        before = current.copy()
        if hidden:
            current.update(names.intersection(self.bars))
        else:
            current.difference_update(names)
        if current != before:
            self.view_revision += 1

    def set_scene_rigid_bars_hidden(self, names: set[str], hidden: bool) -> None:
        if self.active_scene_view == "Completo":
            return
        current = self.scene_view_hidden_rigid_bars[self.active_scene_view]
        before = current.copy()
        if hidden:
            current.update(names.intersection(self.rigid_bars))
        else:
            current.difference_update(names)
        if current != before:
            self.view_revision += 1

    def set_scene_plates_hidden(self, names: set[str], hidden: bool) -> None:
        if self.active_scene_view == "Completo":
            return
        current = self.scene_view_hidden_plates.setdefault(self.active_scene_view, set())
        before = current.copy()
        if hidden:
            current.update(names.intersection(self.plates))
        else:
            current.difference_update(names)
        if current != before:
            self.view_revision += 1

    def show_all_scene_members(self) -> None:
        if self.active_scene_view != "Completo":
            members = self.scene_views[self.active_scene_view]
            rigid_bars = self.scene_view_hidden_rigid_bars[self.active_scene_view]
            plates = self.scene_view_hidden_plates.setdefault(self.active_scene_view, set())
            if members or rigid_bars or plates:
                members.clear()
                rigid_bars.clear()
                plates.clear()
                self.view_revision += 1

    @staticmethod
    def _coordinates(x: float, y: float, z: float) -> tuple[float, float, float]:
        values = float(x), float(y), float(z)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("As coordenadas devem ser números finitos.")
        return values

    @classmethod
    def node_coordinates(cls, x: float, y: float, z: float) -> tuple[float, float, float]:
        """Snap node coordinates in metres to the nearest millimetre.

        Keep file loading at its original precision so opening a legacy model
        cannot silently merge nodes or collapse members.
        """
        return tuple(round(value, 3) or 0.0 for value in cls._coordinates(x, y, z))

    def _ensure_unique_coordinates(self, coordinates: tuple[float, float, float], ignore: str = "") -> None:
        for node in self.nodes.values():
            if node.name != ignore and all(
                math.isclose(a, b, abs_tol=self.coordinate_tolerance, rel_tol=0.0)
                for a, b in zip(coordinates, (node.x, node.y, node.z))
            ):
                raise DuplicateNodeCoordinatesError("Já existe um nó nessa coordenada.")

    def add_node(self, name: str, x: float, y: float, z: float) -> Node:
        name = name.strip()
        if not name:
            raise ValueError("Informe o nome do nó.")
        if name in self.nodes:
            raise ValueError(f"Já existe um nó chamado '{name}'.")
        coordinates = self.node_coordinates(x, y, z)
        self._ensure_unique_coordinates(coordinates)
        node = Node(name, *coordinates)
        self.nodes[name] = node
        self._touch()
        return node

    def update_node(self, name: str, x: float, y: float, z: float) -> Node:
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        self.update_nodes_coordinates({name: (x, y, z)})
        return self.nodes[name]

    def set_node_display_name(self, name: str, value: str) -> None:
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        value = value.strip()
        if value:
            self.node_display_names[name] = value
        else:
            self.node_display_names.pop(name, None)
        self._touch()

    def set_plate_display_name(self, name: str, value: str) -> None:
        if name not in self.plates:
            raise EntityNotFoundError(f"Placa '{name}' não encontrada.")
        value = value.strip()
        if value:
            self.plate_display_names[name] = value
        else:
            self.plate_display_names.pop(name, None)
        self._touch()

    def move_elements(self, targets, offset) -> tuple[str, ...]:
        """Translate each selected/shared vertex once and update connected geometry."""
        if len(offset) != 3 or not all(math.isfinite(float(value)) for value in offset):
            raise ValueError("Informe um deslocamento finito em três coordenadas.")
        names = set()
        for kind, name in targets:
            if kind == "node":
                if name not in self.nodes:
                    raise ValueError(f"Nó '{name}' não encontrado.")
                names.add(name)
            elif kind in {"bar", "rigid_bar"}:
                element = (self.bars if kind == "bar" else self.rigid_bars).get(name)
                if element is None:
                    raise ValueError(f"Elemento '{name}' não encontrado.")
                names.update((element.start_node, element.end_node))
            elif kind == "plate":
                plate = self.plates.get(name)
                if plate is None:
                    raise ValueError(f"Placa '{name}' não encontrada.")
                names.update(plate.vertex_nodes)
            else:
                raise ValueError("Selecione nós, barras ou placas para mover.")
        changes = {
            name: tuple(value + float(delta) for value, delta in zip(
                (self.nodes[name].x, self.nodes[name].y, self.nodes[name].z), offset,
            )) for name in names
        }
        self.update_nodes_coordinates(changes)
        return tuple(sorted(names))

    def update_nodes_coordinates(
        self, changes: dict[str, tuple[float, float, float]],
    ) -> None:
        """Apply node edits and follow shared plate boundary vertices atomically."""
        if not changes:
            return
        for name in changes:
            if name not in self.nodes:
                raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        final = {name: (node.x, node.y, node.z) for name, node in self.nodes.items()}
        for name, coordinates in changes.items():
            final[name] = self.node_coordinates(*coordinates)
        for name in changes:
            coordinates = final[name]
            for other_name, other in final.items():
                if other_name != name and all(
                    math.isclose(a, b, abs_tol=self.coordinate_tolerance, rel_tol=0.0)
                    for a, b in zip(coordinates, other)
                ):
                    raise DuplicateNodeCoordinatesError("Já existe um nó nessa coordenada.")

        moved_nodes = {
            name for name in changes
            if final[name] != (self.nodes[name].x, self.nodes[name].y, self.nodes[name].z)
        }
        updated_plate_contours = {}
        if moved_nodes:
            from osa.services.plate_contour import plate_contour

            for plate in self.plates.values():
                vertex_node_names = plate.vertex_nodes
                vertex_names_by_coordinate = {
                    tuple(point): node_name
                    for point, node_name in zip(plate.contour, vertex_node_names)
                }
                supported_nodes = set()
                for kind, element_name in plate.supports:
                    elements = self.bars if kind == "bar" else self.rigid_bars
                    element = elements.get(element_name)
                    if element is not None:
                        supported_nodes.update((element.start_node, element.end_node))
                for node_name in supported_nodes:
                    node = self.nodes[node_name]
                    vertex_names_by_coordinate.setdefault(
                        (node.x, node.y, node.z), node_name,
                    )
                affected_nodes = moved_nodes & set(vertex_names_by_coordinate.values())
                if not affected_nodes:
                    continue

                moved_vertices = {
                    point: final[node_name]
                    for point, node_name in vertex_names_by_coordinate.items()
                    if node_name in affected_nodes
                }
                contour = tuple(
                    moved_vertices.get(tuple(point), tuple(point))
                    for point in plate.contour
                )
                if contour == plate.contour:
                    continue
                try:
                    ordered_contour = plate_contour(
                        zip(contour, (*contour[1:], contour[0])),
                    )
                except ValueError as error:
                    if "coplanares" in str(error):
                        node_name = ", ".join(sorted(affected_nodes))
                        raise ValueError(
                            f"Não é possível mover o nó {node_name}: a alteração deixaria a "
                            f"placa '{plate.name}' empenada. Mantenha os vértices da placa "
                            "no mesmo plano."
                        ) from error
                    raise ValueError(
                        f"A alteração do nó tornaria inválido o contorno da placa "
                        f"'{plate.name}': {error}"
                    ) from error
                node_names_by_updated_coordinate = {
                    moved_vertices.get(point, point): node_name
                    for point, node_name in vertex_names_by_coordinate.items()
                }
                updated_vertex_nodes = tuple(
                    node_names_by_updated_coordinate[tuple(point)]
                    for point in ordered_contour
                    if tuple(point) in node_names_by_updated_coordinate
                )
                if len(updated_vertex_nodes) != len(ordered_contour):
                    raise ValueError(
                        f"Não foi possível manter os nós dos vértices da placa "
                        f"'{plate.name}' associados ao contorno atualizado."
                    )
                updated_plate_contours[plate.name] = (
                    ordered_contour, updated_vertex_nodes,
                )

        for name in changes:
            self.nodes[name] = replace(self.nodes[name], x=final[name][0],
                                       y=final[name][1], z=final[name][2])
        for name, (contour, vertex_nodes) in updated_plate_contours.items():
            self.plates[name] = replace(
                self.plates[name], contour=contour, vertex_nodes=vertex_nodes,
            )
        self._touch()

    def remove_node(self, name: str) -> None:
        if name not in self.nodes:
            return
        connected = [bar.name for bar in self.bars.values() if name in (bar.start_node, bar.end_node)]
        connected.extend(
            rigid.name for rigid in self.rigid_bars.values()
            if name in (rigid.start_node, rigid.end_node)
        )
        connected.extend(
            plate.name for plate in self.plates.values()
            if name in plate.vertex_nodes
        )
        if connected:
            raise ValueError(
                f"O nó '{name}' está conectado a elementos: {', '.join(connected)}. "
                "Remova-os primeiro."
            )
        del self.nodes[name]
        self._remove_actions_for_target(name)
        self._touch()

    def update_node_supports(self, name: str, supports: tuple[bool, ...]) -> Node:
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        if len(supports) != 6:
            raise ValueError("Informe seis restrições para o nó.")
        node = replace(self.nodes[name], supports=tuple(bool(value) for value in supports))
        self.nodes[name] = node
        self._touch()
        return node

    def update_node_support_stiffness(self, name: str, stiffness: tuple[float, ...]) -> Node:
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        if len(stiffness) != 6:
            raise ValueError("Informe seis rigidezes de mola para o nó.")
        values = tuple(float(value) for value in stiffness)
        if any(not math.isfinite(value) or value < 0.0 for value in values):
            raise ValueError("As rigidezes de mola devem ser números não negativos.")
        node = replace(self.nodes[name], support_stiffness=values)
        self.nodes[name] = node
        self._touch()
        return node

    def update_node_support_directions(self, name: str, directions: tuple[str, ...]) -> Node:
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        if len(directions) != 6 or any(value not in {"-", "=", "+"} for value in directions):
            raise ValueError("Informe seis sentidos válidos para as molas do nó.")
        node = replace(self.nodes[name], support_directions=tuple(directions))
        self.nodes[name] = node
        self._touch()
        return node

    def update_node_component(
        self, name: str, component: NodeComponentAssignment | None,
    ) -> Node:
        """Assign or clear the component instance attached to a node."""
        if name not in self.nodes:
            raise EntityNotFoundError(f"Nó '{name}' não encontrado.")
        if component is not None and (
            not isinstance(component.component_id, str) or not component.component_id.strip()
        ):
            raise ValueError("A identificação do componente é inválida.")
        if component is not None and component.component_id == "base_plate":
            values = dict(component.parameters)
            fixador = values.get("fixador", "Reto")
            if fixador == "Químico":
                fixador = "Reto"
            if fixador not in {"Reto", "Gancho"}:
                raise ValueError("Selecione um tipo de fixador válido.")
            normalized = []
            for key, default in (
                ("largura_mm", 300.0), ("comprimento_mm", 300.0),
                ("espessura_mm", 20.0), ("rotacao_deg", 0.0),
            ):
                value = float(values.get(key, default))
                if not math.isfinite(value):
                    raise ValueError("Os parâmetros da chapa de base devem ser finitos.")
                if key == "rotacao_deg":
                    if not 0.0 <= value <= 259.9:
                        raise ValueError("A rotação da chapa de base deve estar entre 0° e 259,9°.")
                elif value <= 0.0:
                    raise ValueError("As dimensões da chapa de base devem ser positivas e finitas.")
                normalized.append((key, value))
            for key in ("deslocamento_a_mm", "deslocamento_b_mm"):
                value = float(values.get(key, 0.0))
                if not math.isfinite(value):
                    raise ValueError("Os deslocamentos da chapa de base devem ser finitos.")
                normalized.append((key, value))
            normalized.append(("material_fixador", str(values.get("material_fixador", "SAE 1020")).strip()))
            normalized.append(("identificacao_fixador", str(values.get("identificacao_fixador", "")).strip()))
            normalized.append(("fixador", fixador))
            for key in ("fixadores_lado_a", "fixadores_lado_b"):
                raw_count = float(values.get(key, 2))
                if (
                    not math.isfinite(raw_count) or raw_count < 2.0
                    or raw_count > 100.0 or not raw_count.is_integer()
                ):
                    raise ValueError("Cada lado deve ter entre 2 e 100 fixadores inteiros.")
                normalized.append((key, int(raw_count)))
            for key, default in (
                ("distancia_a_mm", 50.0),
                ("comprimento_fixador_mm", 300.0), ("embutimento_mm", 150.0),
            ):
                value = float(values.get(key, default))
                if not math.isfinite(value) or value <= 0.0:
                    raise ValueError("As dimensões dos fixadores devem ser positivas e finitas.")
                normalized.append((key, value))
            plane = str(values.get("plano", "XY+"))
            if plane not in BASE_PLATE_PLANES:
                raise ValueError("Selecione um plano válido para a chapa de base/topo.")
            normalized.append(("material_chapa", str(values.get("material_chapa", "ASTM A36")).strip()))
            normalized.append(("plano", plane))
            if fixador == "Gancho":
                leg = float(values.get("perna_mm", 200.0))
                if not math.isfinite(leg) or leg <= 0.0:
                    raise ValueError("A perna do fixador deve ser positiva e finita.")
                normalized.append(("perna_mm", leg))
                headings = default_hook_headings(dict(normalized))
                for index, radial_heading in enumerate(headings):
                    key = f"rotacao_global_gancho_{index}_deg"
                    legacy_key = f"rotacao_gancho_{index}_deg"
                    if key in values:
                        raw_rotation = float(values[key])
                    elif legacy_key in values:
                        raw_rotation = radial_heading + float(values[legacy_key])
                    else:
                        raw_rotation = radial_heading + float(values.get("rotacao_gancho_deg", 0.0))
                    if not math.isfinite(raw_rotation):
                        raise ValueError("A rotação do gancho deve ser finita.")
                    hook_rotation = round(raw_rotation % 360.0, 1)
                    if hook_rotation >= 360.0:
                        hook_rotation = 0.0
                    normalized.append((key, hook_rotation))
            diameter = float(values.get("diametro_mm", 16.0))
            if not math.isfinite(diameter) or diameter <= 0.0:
                raise ValueError("O diâmetro da barra deve ser positivo e finito.")
            normalized.append(("diametro_mm", diameter))
            parameter_values = dict(normalized)
            if parameter_values["distancia_a_mm"] * 2.0 >= min(
                parameter_values["largura_mm"], parameter_values["comprimento_mm"],
            ):
                raise ValueError("A distância da borda deve ser menor que a metade do menor lado da chapa.")
            if parameter_values["diametro_mm"] * 1.1 >= parameter_values["distancia_a_mm"]:
                raise ValueError("A distância da borda deve acomodar a arruela dos fixadores.")
            minimum_length = (
                parameter_values["embutimento_mm"] + parameter_values["espessura_mm"]
                + parameter_values["diametro_mm"] * 1.25
            )
            if parameter_values["comprimento_fixador_mm"] <= minimum_length:
                raise ValueError(
                    "O comprimento do fixador deve permitir o embutimento, atravessar a chapa "
                    "e receber arruela e porca."
                )
            component = NodeComponentAssignment(component.component_id, tuple(normalized))
        elif component is not None and component.component_id == "stair_plate":
            values = dict(component.parameters)
            normalized = [("madeira_ativa", bool(values.get("madeira_ativa", True))),
                          ("material_chapa", str(values.get("material_chapa", "ASTM A36")).strip())]
            for key, default in (
                ("largura_mm", 200.0), ("comprimento_mm", 300.0),
                ("espessura_mm", 6.3),
                ("madeira_largura_mm", 280.0),
                ("madeira_comprimento_mm", 800.0),
                ("madeira_espessura_mm", 20.0),
            ):
                value = float(values.get(key, default))
                if not math.isfinite(value) or value <= 0.0:
                    raise ValueError("As dimensões da chapa e do degrau devem ser positivas e finitas.")
                normalized.append((key, value))
            for key in (
                "deslocamento_a_mm", "deslocamento_b_mm",
                "madeira_deslocamento_a_mm", "madeira_deslocamento_b_mm",
            ):
                value = float(values.get(key, 0.0))
                if not math.isfinite(value):
                    raise ValueError("Os deslocamentos da chapa e do degrau devem ser finitos.")
                normalized.append((key, value))
            raw_outline = values.get("madeira_geometria_mm", ())
            if raw_outline:
                try:
                    outline = tuple(
                        tuple(float(coordinate) for coordinate in point)
                        for point in raw_outline
                    )
                except (TypeError, ValueError, OverflowError) as error:
                    raise ValueError("As coordenadas do degrau personalizado são inválidas.") from error
                if any(len(point) != 2 for point in outline):
                    raise ValueError("Cada vértice do degrau personalizado deve ter coordenadas X e Y.")
                if len(outline) > 1 and outline[-1] == outline[0]:
                    outline = outline[:-1]
                if len(outline) < 3 or any(
                    not math.isfinite(coordinate)
                    for point in outline for coordinate in point
                ):
                    raise ValueError("O degrau personalizado deve ter ao menos três vértices finitos.")
                if len(set(outline)) != len(outline):
                    raise ValueError("Os vértices do degrau personalizado não podem se repetir.")
                area_twice = sum(
                    first[0] * second[1] - second[0] * first[1]
                    for first, second in zip(outline, (*outline[1:], outline[0]))
                )
                if abs(area_twice) <= 1e-6:
                    raise ValueError("A geometria personalizada do degrau deve delimitar uma área.")
                normalized.append(("madeira_geometria_mm", outline))
            rotation = float(values.get("rotacao_deg", 0.0))
            if not math.isfinite(rotation):
                raise ValueError("A rotação da chapa de degrau deve ser finita.")
            normalized.append(("rotacao_deg", round(rotation % 360.0, 1)))
            component = NodeComponentAssignment(component.component_id, tuple(normalized))
        previous = self.nodes[name]
        node = replace(previous, component=component)
        if node != previous:
            self.nodes[name] = node
            definitions = (
                node_component_definition(previous.component.component_id)
                if previous.component is not None else None,
                node_component_definition(component.component_id) if component is not None else None,
            )
            if any(item is not None and item.interacts_with_model for item in definitions):
                self._touch()
            else:
                self.view_revision += 1
        return node

    def set_reference_axes(self, axes: dict[str, tuple[ReferenceAxis, ...]]) -> None:
        """Replace the named reference axes after validating their per-direction identity."""
        normalized: dict[str, tuple[ReferenceAxis, ...]] = {}
        for direction in ("X", "Y", "Z"):
            labels: set[str] = set()
            values: set[float] = set()
            entries: list[ReferenceAxis] = []
            for axis in axes.get(direction, ()):
                label = str(axis.label).strip().upper()
                value = round(float(axis.value), 3)
                if not label or not label.isascii() or not label.isalnum():
                    raise ValueError("O rótulo do eixo deve conter somente letras e números.")
                if not math.isfinite(value):
                    raise ValueError("O valor do eixo deve ser um número finito.")
                if label in labels or value in values:
                    raise ValueError("Não pode haver rótulos ou valores repetidos no mesmo eixo.")
                labels.add(label)
                values.add(value)
                entries.append(ReferenceAxis(label, value))
            normalized[direction] = tuple(entries)
        if normalized != self.axes:
            self.axes = normalized
            self._touch()

    def _validate_member_nodes(
        self, start_node: str, end_node: str, ignore: str = "",
        *, existing_pairs: set[frozenset[str]] | None = None,
    ) -> None:
        if start_node.casefold() == end_node.casefold():
            raise ValueError("Uma barra deve conectar dois nós diferentes.")
        if start_node not in self.nodes or end_node not in self.nodes:
            raise ValueError("Selecione dois nós válidos.")
        pair = frozenset((start_node, end_node))
        duplicate = pair in existing_pairs if existing_pairs is not None else any(
            bar.name != ignore and frozenset((bar.start_node, bar.end_node)) == pair
            for bar in self.bars.values()
        )
        if duplicate:
            raise DuplicateMemberError("Já existe uma barra entre esses nós.")

    def add_bar(self, name: str, start_node: str, end_node: str, *, template: Bar | None = None) -> Bar:
        name = name.strip()
        if not name:
            raise ValueError("Informe o nome da barra.")
        if name in self.bars:
            raise ValueError(f"Já existe uma barra chamada '{name}'.")
        self._validate_member_nodes(start_node, end_node)
        bar = (
            replace(template, name=name, start_node=start_node, end_node=end_node)
            if template is not None else Bar(name, start_node, end_node)
        )
        self.bars[name] = bar
        self._touch()
        return bar

    add_member = add_bar

    def update_bar(self, name: str, start_node: str, end_node: str) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrada.")
        self._validate_member_nodes(start_node, end_node, ignore=name)
        bar = replace(self.bars[name], start_node=start_node, end_node=end_node)
        self.bars[name] = bar
        self._touch()
        return bar

    update_member = update_bar

    def remove_bar(self, name: str) -> None:
        if name not in self.bars:
            return
        member = self.bars[name]
        del self.bars[name]
        self._remove_detail_subtraction_references("bar", name)
        self._remove_actions_for_target(name)
        self._delete_orphan_nodes((member.start_node, member.end_node))
        self._touch()

    remove_member = remove_bar

    def split_bar(
        self,
        name: str,
        node_names: tuple[str, ...],
        member_names: tuple[str, ...],
        *,
        segment_lengths: tuple[float, ...] | None = None,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Replace one bar with collinear segments and intermediate nodes.

        ``node_names`` supplies names for new internal nodes; nodes already at
        the division points are reused with their properties intact. The generated
        members inherit the source member's analytical properties; releases
        and solid-face offsets remain only at the original outer ends.
        """
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        if len(member_names) != len(node_names) + 1:
            raise ValueError("A divisão deve criar exatamente uma parte a mais que o número de nós internos.")
        if not node_names or not member_names:
            raise ValueError("Informe pelo menos duas partes para dividir a barra.")
        if len(set(node_names)) != len(node_names) or any(node in self.nodes for node in node_names):
            raise ValueError("Não foi possível gerar nomes únicos para os nós da divisão.")
        if len(set(member_names)) != len(member_names):
            raise ValueError("Não foi possível gerar nomes únicos para as barras da divisão.")
        if any(member in self.bars and member != name for member in member_names):
            raise ValueError("Não foi possível gerar nomes únicos para as barras da divisão.")

        source = self.bars[name]
        start = self.nodes[source.start_node]
        end = self.nodes[source.end_node]
        start_coordinates = (start.x, start.y, start.z)
        direction = (end.x - start.x, end.y - start.y, end.z - start.z)
        member_length = math.hypot(*direction)
        split_axis = (
            tuple(value / member_length for value in direction)
            if member_length > self.coordinate_tolerance else None
        )
        if segment_lengths is None:
            positions = tuple(index / len(member_names) for index in range(1, len(member_names)))
        else:
            if len(segment_lengths) != len(member_names):
                raise ValueError("Informe um comprimento para cada segmento.")
            if any(not math.isfinite(value) or value <= self.coordinate_tolerance for value in segment_lengths):
                raise ValueError("Os comprimentos dos segmentos devem ser positivos.")
            total_length = math.fsum(segment_lengths)
            tolerance = max(
                self.coordinate_tolerance,
                member_length * 1e-9,
                0.0000005 * len(segment_lengths),
            )
            if not math.isclose(total_length, member_length, rel_tol=1e-9, abs_tol=tolerance):
                raise ValueError("A soma dos segmentos deve corresponder ao comprimento da barra.")
            cumulative_lengths = tuple(math.fsum(segment_lengths[:index]) for index in range(1, len(segment_lengths)))
            positions = tuple(distance / total_length for distance in cumulative_lengths)
        coordinates = tuple(
            self.node_coordinates(*(start_coordinates[axis] + direction[axis] * ratio for axis in range(3)))
            for ratio in positions
        )
        if len(set(coordinates)) != len(coordinates):
            raise ValueError("A divisão criaria nós coincidentes na precisão de um milímetro.")
        existing_nodes = {
            (node.x, node.y, node.z): node.name for node in self.nodes.values()
        }
        internal_names = tuple(
            existing_nodes.get(coordinate, proposed)
            for proposed, coordinate in zip(node_names, coordinates)
        )
        if source.start_node in internal_names or source.end_node in internal_names:
            raise ValueError("A divisão criaria um segmento de comprimento nulo.")

        chain = (source.start_node, *internal_names, source.end_node)
        pairs = tuple(frozenset((chain[index], chain[index + 1])) for index in range(len(member_names)))
        existing_pairs = {
            frozenset((member.start_node, member.end_node))
            for member in self.bars.values()
            if member.name != name
        }
        if any(pair in existing_pairs for pair in pairs):
            raise DuplicateMemberError("A divisão criaria uma barra que já existe.")

        new_nodes = {
            node_name: Node(node_name, *coordinate)
            for node_name, coordinate in zip(internal_names, coordinates)
            if node_name not in self.nodes
        }
        new_bars = {}
        for index, member_name in enumerate(member_names):
            releases = source.releases
            rotation_percent = source.rotation_flexibility_percent
            if index > 0:
                releases = tuple(False if position % 2 == 0 else value
                                 for position, value in enumerate(releases))
                rotation_percent = tuple(
                    0 if position in (0, 2, 4) else value
                    for position, value in enumerate(rotation_percent)
                )
            if index < len(member_names) - 1:
                releases = tuple(False if position % 2 == 1 else value
                                 for position, value in enumerate(releases))
                rotation_percent = tuple(
                    0 if position in (1, 3, 5) else value
                    for position, value in enumerate(rotation_percent)
                )
            offsets = (
                source.solid_face_offsets[0] if index == 0 else 0.0,
                source.solid_face_offsets[1] if index == len(member_names) - 1 else 0.0,
            )
            angles = (
                source.solid_face_angles[0] if index == 0 else 0.0,
                source.solid_face_angles[1] if index == 0 else 0.0,
                source.solid_face_angles[2] if index == len(member_names) - 1 else 0.0,
                source.solid_face_angles[3] if index == len(member_names) - 1 else 0.0,
            )
            if split_axis is None or index not in {0, len(member_names) - 1}:
                end_cuts = ()
            else:
                endpoint_sign = -1.0 if index == 0 else 1.0
                end_cuts = tuple(
                    cut for cut in source.detail_end_cuts
                    if endpoint_sign * sum(
                        value * axis for value, axis in zip(cut.normal, split_axis)
                    ) > 0.0
                )
            new_bars[member_name] = replace(
                source,
                name=member_name,
                start_node=chain[index],
                end_node=chain[index + 1],
                releases=releases,
                solid_face_offsets=offsets,
                solid_face_angles=angles,
                rotation_flexibility_percent=rotation_percent,
                detail_end_cuts=end_cuts,
            )

        member_actions = tuple(
            action for action in self.actions.values()
            if action.target == name and action.kind.startswith("member_")
        )
        del self.bars[name]
        self.nodes.update(new_nodes)
        self.bars.update(new_bars)
        for hidden in self.scene_views.values():
            if name in hidden:
                hidden.remove(name)
                hidden.update(member_names)

        # Keep existing member actions valid after the source member is gone.
        # A distributed action is copied to every resulting segment, preserving
        # its intensity per unit length and load case.
        for action in member_actions:
            self.actions.pop(action.name, None)
            for index, member_name in enumerate(member_names):
                action_name = action.name if index == 0 else f"{action.name} ({member_name})"
                suffix = 2
                while action_name in self.actions:
                    action_name = f"{action.name} ({member_name}, {suffix})"
                    suffix += 1
                self.actions[action_name] = replace(action, name=action_name, target=member_name)
        self._touch()
        return internal_names, tuple(member_names)

    def join_bars(self, first_name: str, second_name: str) -> Bar:
        """Merge two contiguous, collinear bars and remove their shared node."""
        if first_name == second_name:
            raise ValueError("Selecione dois barras diferentes para unir.")
        if first_name not in self.bars or second_name not in self.bars:
            raise EntityNotFoundError("Uma das barras selecionadas não foi encontrada.")

        first = self.bars[first_name]
        second = self.bars[second_name]
        shared_nodes = {first.start_node, first.end_node}.intersection(
            (second.start_node, second.end_node),
        )
        if len(shared_nodes) != 1:
            raise ValueError("As barras devem compartilhar exatamente um nó para serem unidos.")
        interface = next(iter(shared_nodes))
        first_outer = first.end_node if first.start_node == interface else first.start_node
        second_outer = second.end_node if second.start_node == interface else second.start_node

        connected_members = [
            member.name for member in self.bars.values()
            if member.name not in {first_name, second_name}
            and interface in (member.start_node, member.end_node)
        ]
        connected_rigids = [
            rigid.name for rigid in self.rigid_bars.values()
            if interface in (rigid.start_node, rigid.end_node)
        ]
        if connected_members or connected_rigids:
            connections = ", ".join((*connected_members, *connected_rigids))
            raise ValueError(
                f"O nó de interface pertence a outros elementos: {connections}."
            )
        interface_node = self.nodes[interface]
        if any(interface_node.supports):
            raise ValueError("O nó de interface possui apoios e não pode ser removido.")
        if any(
            action.target == interface and action.kind.startswith("node_")
            for action in self.actions.values()
        ):
            raise ValueError("O nó de interface possui ações nodais e não pode ser removido.")

        first_point = self.nodes[first_outer]
        second_point = self.nodes[second_outer]
        vector_a = (
            interface_node.x - first_point.x,
            interface_node.y - first_point.y,
            interface_node.z - first_point.z,
        )
        vector_b = (
            second_point.x - interface_node.x,
            second_point.y - interface_node.y,
            second_point.z - interface_node.z,
        )
        length_a = math.sqrt(sum(value * value for value in vector_a))
        length_b = math.sqrt(sum(value * value for value in vector_b))
        if length_a <= self.coordinate_tolerance or length_b <= self.coordinate_tolerance:
            raise ValueError("As barras devem possuir comprimento positivo para serem unidos.")
        cross = (
            vector_a[1] * vector_b[2] - vector_a[2] * vector_b[1],
            vector_a[2] * vector_b[0] - vector_a[0] * vector_b[2],
            vector_a[0] * vector_b[1] - vector_a[1] * vector_b[0],
        )
        cross_length = math.sqrt(sum(value * value for value in cross))
        direction = sum(a * b for a, b in zip(vector_a, vector_b)) / (length_a * length_b)
        outer_length = math.hypot(*(a + b for a, b in zip(vector_a, vector_b)))
        # A split diagonal can move its interface slightly off the original
        # line when rounded. Allow only the displacement of one grid snap.
        if (
            cross_length > max(1e-9 * length_a * length_b, self.node_rounding_tolerance * outer_length)
            or direction <= 0.0
        ):
            raise ValueError("As barras devem ser colineares e seguir na mesma direção.")

        if first.start_node == interface:
            start_node, end_node = second_outer, first_outer
        else:
            start_node, end_node = first_outer, second_outer
        pair = frozenset((start_node, end_node))
        if any(
            member.name not in {first_name, second_name}
            and frozenset((member.start_node, member.end_node)) == pair
            for member in self.bars.values()
        ):
            raise DuplicateMemberError("Já existe uma barra entre as extremidades da união.")

        def endpoint_data(
            member: Bar, node_name: str,
        ) -> tuple[tuple[bool, ...], float, tuple[float, float]]:
            if member.start_node == node_name:
                return member.releases[:6], member.solid_face_offsets[0], member.solid_face_angles[:2]
            return member.releases[6:], member.solid_face_offsets[1], member.solid_face_angles[2:]

        start_member = first if start_node == first_outer else second
        end_member = first if end_node == first_outer else second
        start_releases, start_offset, start_angles = endpoint_data(start_member, start_node)
        end_releases, end_offset, end_angles = endpoint_data(end_member, end_node)
        joined = replace(
            first,
            start_node=start_node,
            end_node=end_node,
            releases=start_releases + end_releases,
            solid_face_offsets=(start_offset, end_offset),
            solid_face_angles=start_angles + end_angles,
        )

        first_action_keys = {
            (action.kind, action.components, action.load_case)
            for action in self.actions.values()
            if action.target == first_name and action.kind.startswith("member_")
        }
        for action_name, action in tuple(self.actions.items()):
            if action.target != second_name or not action.kind.startswith("member_"):
                continue
            action_key = action.kind, action.components, action.load_case
            if action_key in first_action_keys:
                del self.actions[action_name]
            else:
                self.actions[action_name] = replace(action, target=first_name)
                first_action_keys.add(action_key)

        self.bars[first_name] = joined
        del self.bars[second_name]
        del self.nodes[interface]
        self._touch()
        return joined

    def group_verification_elements(self, member_names: tuple[str, ...]) -> dict[str, object]:
        """Group a connected collinear chain for selection in Verification."""
        names = tuple(dict.fromkeys(member_names))
        if len(names) < 2:
            raise ValueError("Selecione pelo menos duas barras para agrupar.")
        if any(name not in self.bars for name in names):
            raise EntityNotFoundError("Uma das barras selecionadas não foi encontrada.")
        if any(set(names).intersection(group["members"]) for group in self.verification_element_groups):
            raise ValueError("Uma ou mais barras já pertencem a um grupo de elementos.")
        first_bar = self.bars[names[0]]
        section_signature = (
            first_bar.section,
            first_bar.profile,
            tuple(sorted(first_bar.geometry_dict().items())),
            first_bar.section_mirrored,
        )
        for name in names[1:]:
            bar = self.bars[name]
            if (
                bar.section,
                bar.profile,
                tuple(sorted(bar.geometry_dict().items())),
                bar.section_mirrored,
            ) != section_signature:
                raise ValueError("As barras devem possuir a mesma seção para serem agrupadas.")
        connected = {names[0]}
        while True:
            endpoints = {
                node for name in connected
                for node in (self.bars[name].start_node, self.bars[name].end_node)
            }
            expanded = connected | {
                name for name in names
                if endpoints.intersection((self.bars[name].start_node, self.bars[name].end_node))
            }
            if expanded == connected:
                break
            connected = expanded
        if len(connected) != len(names):
            raise ValueError("As barras devem formar uma sequência conectada na mesma reta.")
        points = [
            (self.nodes[node_name].x, self.nodes[node_name].y, self.nodes[node_name].z)
            for name in names
            for node_name in (self.bars[name].start_node, self.bars[name].end_node)
        ]
        # Use the longest span across the selected chain as its reference axis.
        # A short first segment can have a slightly different slope after its
        # coordinates are rounded, even when the full chain follows one line.
        origin, end = max(
            ((first, second) for index, first in enumerate(points) for second in points[index + 1:]),
            key=lambda pair: sum((right - left) ** 2 for left, right in zip(*pair)),
        )
        direction = tuple(right - left for left, right in zip(origin, end))
        length = math.sqrt(sum(v * v for v in direction))
        if length <= self.coordinate_tolerance:
            raise ValueError("As barras devem possuir comprimento positivo.")
        for point in points:
            delta = tuple(value - base for value, base in zip(point, origin))
            cross = (
                direction[1] * delta[2] - direction[2] * delta[1],
                direction[2] * delta[0] - direction[0] * delta[2],
                direction[0] * delta[1] - direction[1] * delta[0],
            )
            distance = math.sqrt(sum(value * value for value in cross)) / length
            if distance > self.node_rounding_tolerance:
                raise ValueError("As barras devem estar alinhadas na mesma reta.")
        group = {"members": names, "name": ""}
        self.verification_element_groups.append(group)
        self._touch_verification_group(names)
        return group

    def ungroup_verification_elements(self, member_name: str) -> dict[str, object]:
        """Remove the verification group containing a selected member."""
        group = self.verification_group_for(member_name)
        if group is None:
            raise ValueError(f"A barra '{member_name}' não pertence a um grupo de elementos.")
        self.verification_element_groups.remove(group)
        self._touch_verification_group(tuple(group["members"]))
        return group

    def _touch_verification_group(self, member_names: tuple[str, ...]) -> None:
        """Invalidate only verification results whose element identity changed."""
        affected = set(member_names)
        for key in tuple(self.verification_results):
            if key.startswith("bar:") and key[4:] in affected:
                del self.verification_results[key]
            elif key.startswith("group:") and affected.intersection(key[6:].split("|")):
                del self.verification_results[key]
        # Grouping changes memorial identities, not the analyzed structure.
        self.verification_group_revision += 1
        self.view_revision += 1

    def verification_group_for(self, member_name: str) -> dict[str, object] | None:
        return next((group for group in self.verification_element_groups if member_name in group["members"]), None)

    def set_verification_element_name(self, member_names: tuple[str, ...], value: str) -> None:
        names = tuple(dict.fromkeys(member_names))
        if len(names) > 1:
            group = self.verification_group_for(names[0])
            if group is not None and tuple(group["members"]) == names:
                if group.get("name", "") == value:
                    return
                group["name"] = value
                # Verification labels are presentation metadata. Persist them
                # without invalidating structural analysis or verification results.
                self.view_revision += 1
                return
        changed = False
        for name in names:
            if name in self.bars and self.verification_element_names.get(name, "") != value:
                self.verification_element_names[name] = value
                changed = True
        if changed:
            # Member labels are presentation metadata, not structural inputs.
            self.view_revision += 1

    join_members = join_bars

    def join_selected_members(self, member_names: tuple[str, ...]) -> Bar:
        """Merge a connected collinear chain, committing only after all checks pass."""
        names = tuple(dict.fromkeys(member_names))
        if len(names) < 2:
            raise ValueError("Selecione pelo menos dois barras diferentes para unir.")
        if any(name not in self.bars for name in names):
            raise EntityNotFoundError("Uma das barras selecionadas não foi encontrada.")

        # Join in an isolated model so a failure at the last interface cannot
        # leave the earlier members merged or discard loads/results/views.
        candidate = StructuralModel()
        candidate.nodes = self.nodes.copy()
        candidate.bars = self.bars.copy()
        candidate.rigid_bars = self.rigid_bars.copy()
        candidate.actions = self.actions.copy()
        first_name = names[0]
        remaining = list(names[1:])
        while remaining:
            first = candidate.bars[first_name]
            endpoints = {first.start_node, first.end_node}
            next_name = next((
                name for name in remaining
                if endpoints.intersection((candidate.bars[name].start_node, candidate.bars[name].end_node))
            ), None)
            if next_name is None:
                raise ValueError("As barras devem formar uma sequência conectada na mesma reta.")
            candidate.join_bars(first_name, next_name)
            remaining.remove(next_name)

        self.nodes.clear()
        self.nodes.update(candidate.nodes)
        self.bars.clear()
        self.bars.update(candidate.bars)
        self.actions.clear()
        self.actions.update(candidate.actions)
        self._touch()
        return self.bars[first_name]

    def copy_element_properties(self, kind, source_name, target_name, properties):
        """Copy selected properties without changing identity, geometry or positioning."""
        if kind == "bar":
            if "offsets" in properties:
                raise ValueError("Deslocamentos não podem ser copiados na Geometria.")
            return self.copy_bar_properties(source_name, target_name, properties)
        fields = {
            "node": {"component": ("component",), "restrictions": (
                "supports", "support_stiffness", "support_directions",
            )},
            "plate": {"color": ("color",), "material": ("material",),
                      "section": ("thickness_mm",), "restrictions": (
                          "restrictions", "restriction_stiffness", "restriction_directions",
                      )},
        }.get(kind)
        if fields is None or not properties or set(properties).difference(fields):
            raise ValueError("Selecione propriedades válidas para copiar.")
        collection = self.nodes if kind == "node" else self.plates
        if source_name == target_name:
            raise ValueError("Selecione referência e destino diferentes.")
        if source_name not in collection or target_name not in collection:
            raise ValueError("Referência ou destino não encontrado.")
        source = collection[source_name]
        changes = {field: getattr(source, field) for key in properties for field in fields[key]}
        collection[target_name] = replace(collection[target_name], **changes)
        self._touch()
        return collection[target_name]

    def copy_bar_properties(
        self,
        source_name: str,
        target_name: str,
        properties: frozenset[str],
    ) -> Bar:
        """Copy the selected member properties from one bar to another."""
        available = {
            "color", "material", "section", "rotation", "offsets", "releases",
        }
        if source_name == target_name:
            raise ValueError("Selecione barras de referência e destino diferentes.")
        if source_name not in self.bars or target_name not in self.bars:
            raise EntityNotFoundError("A barra de referência ou destino não foi encontrada.")
        if not properties:
            raise ValueError("Selecione pelo menos uma propriedade para copiar.")
        unknown = properties.difference(available)
        if unknown:
            raise ValueError("Foram solicitadas propriedades de barra desconhecidas.")

        source = self.bars[source_name]
        target = self.bars[target_name]
        changes = {}
        if "color" in properties:
            changes["color"] = source.color
        if "material" in properties:
            changes["material"] = source.material
            changes["material_values"] = source.material_values
        if "section" in properties:
            changes["section"] = source.section
            changes["profile"] = source.profile
            changes["section_geometry"] = source.section_geometry
            changes["section_mirrored"] = source.section_mirrored
        if "rotation" in properties:
            changes["rotation"] = source.rotation
        if "offsets" in properties:
            changes["solid_face_offsets"] = source.solid_face_offsets
            changes["solid_section_offsets"] = source.solid_section_offsets
            changes["solid_face_angles"] = source.solid_face_angles
        if "releases" in properties:
            changes["releases"] = source.releases
            changes["rotation_flexibility_percent"] = source.rotation_flexibility_percent
            changes["tension_only"] = source.tension_only
        copied = replace(target, **changes)
        self.bars[target_name] = copied
        self._touch()
        return copied

    copy_member_properties = copy_bar_properties

    def copy_elements(
        self,
        node_names: tuple[str, ...],
        member_names: tuple[str, ...],
        offset: tuple[float, float, float],
        rigid_bar_names: tuple[str, ...] = (),
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Copy selected nodes, members, and rigid bars by translating them.

        Existing nodes at the destination coordinates are reused.  Members
        whose endpoint pair already exists are skipped, which makes copying
        onto an existing position idempotent.
        """
        copied_nodes, copied_members, _copied_plates = self.copy_elements_with_plates(
            node_names, member_names, offset, rigid_bar_names, (),
        )
        return copied_nodes, copied_members

    def copy_elements_with_plates(
        self,
        node_names: tuple[str, ...],
        member_names: tuple[str, ...],
        offset: tuple[float, float, float],
        rigid_bar_names: tuple[str, ...] = (),
        plate_names: tuple[str, ...] = (),
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Copy selected nodes, members, rigid bars and plates by translation."""
        selected_nodes = tuple(dict.fromkeys(node_names))
        selected_members = tuple(dict.fromkeys(member_names))
        selected_rigid_bars = tuple(dict.fromkeys(rigid_bar_names))
        selected_plates = tuple(dict.fromkeys(plate_names))
        if not selected_nodes and not selected_members and not selected_rigid_bars and not selected_plates:
            raise ValueError("Selecione pelo menos um nó ou elemento para copiar.")
        if any(name not in self.nodes for name in selected_nodes):
            raise EntityNotFoundError("Um dos nós selecionados não foi encontrado.")
        if any(name not in self.bars for name in selected_members):
            raise EntityNotFoundError("Uma das barras selecionadas não foi encontrada.")
        if any(name not in self.rigid_bars for name in selected_rigid_bars):
            raise EntityNotFoundError("Uma das barras rígidas selecionadas não foi encontrada.")
        if any(name not in self.plates for name in selected_plates):
            raise EntityNotFoundError("Uma das placas selecionadas não foi encontrada.")
        for plate_name in selected_plates:
            plate = self.plates[plate_name]
            if len(plate.vertex_nodes) != len(plate.contour) or any(
                node_name not in self.nodes for node_name in plate.vertex_nodes
            ):
                raise ValueError(
                    f"A placa '{plate_name}' não possui nós válidos associados aos vértices."
                )

        try:
            translation = tuple(float(value) for value in offset)
        except (TypeError, ValueError) as error:
            raise ValueError("O deslocamento da cópia é inválido.") from error
        if len(translation) != 3 or not all(math.isfinite(value) for value in translation):
            raise ValueError("O deslocamento da cópia deve possuir três números finitos.")
        dx, dy, dz = translation

        source_node_names = list(selected_nodes)
        for member_name in selected_members:
            member = self.bars[member_name]
            for node_name in (member.start_node, member.end_node):
                if node_name not in source_node_names:
                    source_node_names.append(node_name)
        for rigid_name in selected_rigid_bars:
            rigid = self.rigid_bars[rigid_name]
            for node_name in (rigid.start_node, rigid.end_node):
                if node_name not in source_node_names:
                    source_node_names.append(node_name)
        for plate_name in selected_plates:
            for node_name in self.plates[plate_name].vertex_nodes:
                if node_name not in source_node_names:
                    source_node_names.append(node_name)

        def translated_coordinates(node: Node) -> tuple[float, float, float]:
            return self.node_coordinates(node.x + dx, node.y + dy, node.z + dz)

        def same_coordinates(first: tuple[float, float, float], second: tuple[float, float, float]) -> bool:
            return all(
                math.isclose(a, b, abs_tol=self.coordinate_tolerance, rel_tol=0.0)
                for a, b in zip(first, second)
            )

        new_nodes: dict[str, Node] = {}
        node_map: dict[str, str] = {}
        next_node_index = 1
        for source_name in source_node_names:
            source = self.nodes[source_name]
            coordinates = translated_coordinates(source)
            existing_name = next(
                (
                    name for name, node in self.nodes.items()
                    if same_coordinates(coordinates, (node.x, node.y, node.z))
                ),
                None,
            )
            if existing_name is None:
                existing_name = next(
                    (
                        name for name, node in new_nodes.items()
                        if same_coordinates(coordinates, (node.x, node.y, node.z))
                    ),
                    None,
                )
            if existing_name is None:
                while f"N{next_node_index}" in self.nodes or f"N{next_node_index}" in new_nodes:
                    next_node_index += 1
                existing_name = f"N{next_node_index}"
                next_node_index += 1
                new_nodes[existing_name] = replace(
                    source if source_name in selected_nodes else Node(existing_name, *coordinates),
                    name=existing_name,
                    x=coordinates[0],
                    y=coordinates[1],
                    z=coordinates[2],
                )
            node_map[source_name] = existing_name

        existing_pairs = {
            frozenset((member.start_node, member.end_node))
            for member in self.bars.values()
        }
        new_bars: dict[str, Bar] = {}
        copied_member_map: dict[str, str] = {}
        next_member_index = 1
        for source_name in selected_members:
            source = self.bars[source_name]
            start_node = node_map[source.start_node]
            end_node = node_map[source.end_node]
            if start_node == end_node:
                raise ValueError("A cópia criaria uma barra de comprimento zero na precisão de um milímetro.")
            pair = frozenset((start_node, end_node))
            if pair in existing_pairs:
                copied_member_map[source_name] = next(
                    name for name, member in (*self.bars.items(), *new_bars.items())
                    if frozenset((member.start_node, member.end_node)) == pair
                )
                continue
            while f"B{next_member_index}" in self.bars or f"B{next_member_index}" in new_bars:
                next_member_index += 1
            member_name = f"B{next_member_index}"
            next_member_index += 1
            new_bars[member_name] = replace(
                source,
                name=member_name,
                start_node=start_node,
                end_node=end_node,
            )
            copied_member_map[source_name] = member_name
            existing_pairs.add(pair)

        existing_rigid_pairs = {
            frozenset((rigid.start_node, rigid.end_node))
            for rigid in self.rigid_bars.values()
        }
        new_rigid_bars: dict[str, RigidBar] = {}
        copied_rigid_map: dict[str, str] = {}
        for source_name in selected_rigid_bars:
            source = self.rigid_bars[source_name]
            start_node = node_map[source.start_node]
            end_node = node_map[source.end_node]
            if start_node == end_node:
                raise ValueError("A cópia criaria uma barra rígida de comprimento zero.")
            pair = frozenset((start_node, end_node))
            if pair in existing_rigid_pairs:
                copied_rigid_map[source_name] = next(
                    name for name, rigid in (*self.rigid_bars.items(), *new_rigid_bars.items())
                    if frozenset((rigid.start_node, rigid.end_node)) == pair
                )
                continue
            rigid_name = f"{start_node}-{end_node}"
            if rigid_name in self.rigid_bars or rigid_name in new_rigid_bars:
                raise ValueError(f"Já existe uma barra rígida chamada '{rigid_name}'.")
            new_rigid_bars[rigid_name] = RigidBar(rigid_name, start_node, end_node)
            copied_rigid_map[source_name] = rigid_name
            existing_rigid_pairs.add(pair)

        def same_contour(first, second) -> bool:
            if len(first) != len(second):
                return False
            count = len(first)
            for ordered in (second, tuple(reversed(second))):
                for shift in range(count):
                    if all(
                        same_coordinates(first[index], ordered[(index + shift) % count])
                        for index in range(count)
                    ):
                        return True
            return False

        new_plates: dict[str, Plate] = {}
        copied_plate_names: list[str] = []
        copied_plate_sources: dict[str, str] = {}
        next_plate_index = 1
        for source_name in selected_plates:
            source = self.plates[source_name]
            contour = tuple(
                (
                    new_nodes[node_map[node_name]].x,
                    new_nodes[node_map[node_name]].y,
                    new_nodes[node_map[node_name]].z,
                ) if node_map[node_name] in new_nodes else (
                    self.nodes[node_map[node_name]].x,
                    self.nodes[node_map[node_name]].y,
                    self.nodes[node_map[node_name]].z,
                )
                for node_name in source.vertex_nodes
            )
            if any(same_contour(contour, plate.contour) for plate in self.plates.values()) or any(
                same_contour(contour, plate.contour) for plate in new_plates.values()
            ):
                continue
            while f"P{next_plate_index}" in self.plates or f"P{next_plate_index}" in new_plates:
                next_plate_index += 1
            plate_name = f"P{next_plate_index}"
            next_plate_index += 1
            support_map = {
                **{("bar", old): ("bar", new) for old, new in copied_member_map.items()},
                **{("rigid_bar", old): ("rigid_bar", new) for old, new in copied_rigid_map.items()},
            }
            supports = tuple(support_map.get(item, item) for item in source.supports)
            remapped_support_names = {
                old_name: new_item[1]
                for (kind, old_name), new_item in support_map.items()
                if (kind, old_name) in source.supports
            }
            edge_positioning = tuple(
                (remapped_support_names.get(edge_name, edge_name), displacement, angle)
                for edge_name, displacement, angle in source.edge_positioning
            )
            new_plates[plate_name] = replace(
                source,
                name=plate_name,
                contour=contour,
                supports=supports,
                edge_positioning=edge_positioning,
                vertex_nodes=tuple(node_map[node_name] for node_name in source.vertex_nodes),
            )
            copied_plate_names.append(plate_name)
            copied_plate_sources[source_name] = plate_name

        if new_nodes or new_bars or new_rigid_bars or new_plates:
            self.nodes.update(new_nodes)
            self.bars.update(new_bars)
            self.rigid_bars.update(new_rigid_bars)
            self.plates.update(new_plates)
            for hidden in self.scene_view_hidden_plates.values():
                hidden.update(
                    copied_name for source_name, copied_name in copied_plate_sources.items()
                    if source_name in hidden
                )
            self._touch()
        return tuple(new_nodes), tuple(new_bars), tuple(copied_plate_names)

    def _validate_rigid_bar_nodes(
        self, start_node: str, end_node: str, ignore: str = "",
        *, existing_pairs: set[frozenset[str]] | None = None,
    ) -> None:
        if start_node.casefold() == end_node.casefold():
            raise ValueError("Uma barra rígida deve conectar dois nós diferentes.")
        if start_node not in self.nodes or end_node not in self.nodes:
            raise ValueError("Selecione dois nós válidos.")
        pair = frozenset((start_node, end_node))
        duplicate = pair in existing_pairs if existing_pairs is not None else any(
            rigid.name != ignore
            and frozenset((rigid.start_node, rigid.end_node)) == pair
            for rigid in self.rigid_bars.values()
        )
        if duplicate:
            raise ValueError("Já existe uma barra rígida entre esses nós.")

    def add_rigid_bar(self, start_node: str, end_node: str) -> RigidBar:
        self._validate_rigid_bar_nodes(start_node, end_node)
        name = f"{start_node}-{end_node}"
        if name in self.rigid_bars:
            raise ValueError(f"Já existe uma barra rígida chamada '{name}'.")
        rigid = RigidBar(name, start_node, end_node)
        self.rigid_bars[name] = rigid
        self._touch()
        return rigid

    def update_rigid_bar(self, name: str, start_node: str, end_node: str) -> RigidBar:
        if name not in self.rigid_bars:
            raise EntityNotFoundError(f"Barra rígida '{name}' não encontrada.")
        self._validate_rigid_bar_nodes(start_node, end_node, ignore=name)
        new_name = f"{start_node}-{end_node}"
        if new_name != name and new_name in self.rigid_bars:
            raise ValueError(f"Já existe uma barra rígida chamada '{new_name}'.")
        rigid = RigidBar(new_name, start_node, end_node)
        del self.rigid_bars[name]
        self.rigid_bars[new_name] = rigid
        self._touch()
        return rigid

    def split_rigid_bar(
        self, name: str, node_name: str, coordinates: tuple[float, float, float],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Replace one rigid link with two collinear links through a new node."""
        source = self.rigid_bars.get(name)
        if source is None:
            raise EntityNotFoundError(f"Barra rígida '{name}' não encontrada.")
        node_name = node_name.strip()
        if not node_name or node_name in self.nodes:
            raise ValueError("Não foi possível gerar um nome único para o nó da divisão.")
        point = self.node_coordinates(*coordinates)
        self._ensure_unique_coordinates(point)
        start = self.nodes[source.start_node]
        end = self.nodes[source.end_node]
        origin = (start.x, start.y, start.z)
        direction = (end.x - start.x, end.y - start.y, end.z - start.z)
        length_squared = math.fsum(value * value for value in direction)
        if length_squared <= self.coordinate_tolerance ** 2:
            raise ValueError("A barra rígida precisa possuir comprimento positivo para ser dividida.")
        delta = tuple(point[index] - origin[index] for index in range(3))
        fraction = math.fsum(delta[index] * direction[index] for index in range(3)) / length_squared
        projected = tuple(origin[index] + fraction * direction[index] for index in range(3))
        line_distance = math.sqrt(math.fsum(
            (point[index] - projected[index]) ** 2 for index in range(3)
        ))
        length = math.sqrt(length_squared)
        if (
            line_distance > max(self.coordinate_tolerance * 10, self.node_rounding_tolerance)
            or not 0.0 < fraction < 1.0
            or min(fraction * length, (1.0 - fraction) * length) <= self.coordinate_tolerance
        ):
            raise ValueError("O nó da divisão deve estar no interior da barra rígida.")
        first_name = f"{source.start_node}-{node_name}"
        second_name = f"{node_name}-{source.end_node}"
        if (
            first_name == second_name
            or first_name in self.rigid_bars
            or second_name in self.rigid_bars
        ):
            raise ValueError("Não foi possível gerar nomes únicos para as barras rígidas da divisão.")

        node = Node(node_name, *point)
        first = RigidBar(first_name, source.start_node, node_name)
        second = RigidBar(second_name, node_name, source.end_node)
        del self.rigid_bars[name]
        self.nodes[node_name] = node
        self.rigid_bars[first_name] = first
        self.rigid_bars[second_name] = second
        for hidden in self.scene_view_hidden_rigid_bars.values():
            if name in hidden:
                hidden.remove(name)
                hidden.update((first_name, second_name))
        self._touch()
        return (node_name,), (first_name, second_name)

    def remove_rigid_bar(self, name: str) -> None:
        if name not in self.rigid_bars:
            return
        rigid = self.rigid_bars[name]
        del self.rigid_bars[name]
        self._remove_actions_for_target(name)
        self._delete_orphan_nodes((rigid.start_node, rigid.end_node))
        self._touch()

    def _orphan_node_names(
        self,
        candidates: Iterable[str],
        *,
        removing_bars: set[str] | None = None,
        removing_rigid_bars: set[str] | None = None,
    ) -> tuple[str, ...]:
        """Find candidate nodes unused by remaining bars, rigid bars, or plates."""
        removed_bars = removing_bars or set()
        removed_rigid_bars = removing_rigid_bars or set()
        connected = {
            node_name
            for name, member in self.bars.items()
            if name not in removed_bars
            for node_name in (member.start_node, member.end_node)
        }
        connected.update(
            node_name
            for name, rigid in self.rigid_bars.items()
            if name not in removed_rigid_bars
            for node_name in (rigid.start_node, rigid.end_node)
        )
        connected.update(
            node_name
            for plate in self.plates.values()
            for node_name in plate.vertex_nodes
        )
        return tuple(
            name for name in dict.fromkeys(candidates)
            if name in self.nodes and name not in connected
        )

    def _delete_orphan_nodes(self, candidates: Iterable[str]) -> tuple[str, ...]:
        """Delete unconnected candidate nodes and any actions targeting them."""
        orphaned = self._orphan_node_names(candidates)
        for name in orphaned:
            del self.nodes[name]
            self._remove_actions_for_target(name)
        return orphaned

    def remove_orphaned_actions(self) -> tuple[str, ...]:
        """Remove actions whose target no longer exists in the model."""
        valid_targets = set(self.nodes) | set(self.bars) | set(self.rigid_bars) | set(self.plates)
        orphaned = tuple(
            name for name, action in self.actions.items()
            if action.target not in valid_targets
        )
        if not orphaned:
            return ()
        for name in orphaned:
            del self.actions[name]
        self._touch()
        return orphaned

    def _remove_actions_for_target(self, target: str) -> None:
        for name, action in tuple(self.actions.items()):
            if action.target == target:
                del self.actions[name]

    def update_bar_material(self, name: str, material: str, values: tuple[float, ...]) -> Bar:
        # Member snapshots only need the four elastic/self-weight properties;
        # strength values are read from the assigned material during design checks.
        self.bars[name] = replace(self.bars[name], material=material, material_values=tuple(values[:4]))
        self._touch()
        return self.bars[name]

    def update_bar_section(self, name: str, section: str) -> Bar:
        self.bars[name] = replace(
            self.bars[name], section=section, profile="", section_geometry=(),
            section_mirrored=False,
        )
        self._touch()
        return self.bars[name]

    def update_member_profile(self, name: str, profile: str, geometry: dict[str, float]) -> Bar:
        self.bars[name] = replace(
            self.bars[name], profile=profile, section_geometry=tuple((key, float(value)) for key, value in geometry.items())
        )
        self._touch()
        return self.bars[name]

    @staticmethod
    def _calculation_property_value(property_name: str, value: float) -> float:
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("O valor da propriedade de cálculo deve ser finito.")
        limits = {
            "Ly": (0.0, math.inf), "Lz": (0.0, math.inf),
            "Lt": (0.0, math.inf), "Lb": (0.0, math.inf),
            "Ct": (0.0, 1.0), "Cb": (1.0, math.inf),
            "a_web": (0.0, math.inf), "An0": (0.0, math.inf), "CtAn": (0.0, math.inf),
            "ri_formed": (0.0, math.inf),
            "Lm": (0.0, math.inf), "kphi": (0.0, math.inf),
            "Cby": (1.0, math.inf), "Cbz": (1.0, math.inf),
            "Cmy": (0.0, math.inf), "Cmz": (0.0, math.inf),
            "F_mesa": (-1.0, 1.0), "F_vao": (0.0, 10.0), "F_relacao": (0.0, math.inf),
        }
        if property_name not in limits:
            raise ValueError("Propriedade de cálculo desconhecida.")
        minimum, maximum = limits[property_name]
        if property_name == "F_mesa":
            if value not in (-1., 1.):
                raise ValueError("Selecione a mesa superior ou inferior.")
        elif property_name == "F_vao":
            if not 0 < value < 10:
                raise ValueError("O vão do Anexo F deve ser inferior a 10 m.")
        elif property_name == "Cb":
            if value < minimum:
                raise ValueError("Cb deve ser maior ou igual a 1,0.")
        elif property_name in {"Cby", "Cbz"}:
            if value < minimum:
                raise ValueError(f"{property_name} deve ser maior ou igual a 1,0.")
        elif property_name in {"Cmy", "Cmz"}:
            if value <= 0:
                raise ValueError(f"{property_name} deve ser maior que zero.")
        elif property_name == "ri_formed":
            if value < minimum:
                raise ValueError("O raio interno de dobra deve ser maior ou igual a zero.")
        elif property_name == "Lm":
            if value <= 0:
                raise ValueError("Lm deve ser maior que zero.")
        elif property_name == "kphi":
            if value < 0:
                raise ValueError("kφ deve ser maior ou igual a zero.")
        elif value <= minimum or value > maximum:
            if property_name == "Ct":
                raise ValueError("Ct deve ser maior que zero e no máximo 1,0.")
            raise ValueError(f"{property_name} deve ser maior que zero.")
        return value

    def update_bar_calculation_property(
        self, name: str, property_name: str, value: float | None,
    ) -> Bar:
        """Set or clear one design-check override without invalidating analysis."""
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        if property_name not in {"Ly", "Lz", "Lt", "Lb", "Ct", "Cb", "a_web", "An0", "CtAn", "ri_formed", "Lm", "kphi", "Cby", "Cbz", "Cmy", "Cmz", "F_mesa", "F_vao", "F_relacao"}:
            raise ValueError("Propriedade de cálculo desconhecida.")
        overrides = dict(self.bars[name].calculation_property_overrides)
        if value is None:
            overrides.pop(property_name, None)
        else:
            overrides[property_name] = self._calculation_property_value(property_name, value)
        ordered = tuple((key, overrides[key]) for key in ("Ly", "Lz", "Lt", "Lb", "Ct", "Cb", "a_web", "An0", "CtAn", "ri_formed", "Lm", "kphi", "Cby", "Cbz", "Cmy", "Cmz", "F_mesa", "F_vao", "F_relacao")
                        if key in overrides)
        if ordered == self.bars[name].calculation_property_overrides:
            return self.bars[name]
        self.bars[name] = replace(self.bars[name], calculation_property_overrides=ordered)
        self.calculation_properties_revision += 1
        self._restraint_lengths_cache = None
        if not getattr(self, "_preserve_analysis_on_touch", False):
            group = self.verification_group_for(name)
            affected_names = set(group["members"]) if group else {name}
            for key in tuple(self.verification_results):
                if key == f"bar:{name}":
                    del self.verification_results[key]
                elif key.startswith("group:") and affected_names.intersection(key[6:].split("|")):
                    del self.verification_results[key]
        self.view_revision += 1
        return self.bars[name]

    def update_member_section_mirrored(self, name: str, mirrored: bool) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(self.bars[name], section_mirrored=bool(mirrored))
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_rotation(value: int | float) -> int | float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("A rotação da barra deve ser um número em graus.")  # noqa: TRY004
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("A rotação da barra deve ser um número finito.")
        normalized = round(value % 360.0, 2)
        if normalized >= 360.0 or normalized == 0.0:
            return 0
        if normalized.is_integer():
            return int(normalized)
        return normalized

    def update_member_rotation(self, name: str, rotation: int | float) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        rotation = self._member_rotation(rotation)
        self.bars[name] = replace(self.bars[name], rotation=rotation)
        self._touch()
        return self.bars[name]

    def update_member_tension_only(self, name: str, enabled: bool) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(self.bars[name], tension_only=bool(enabled))
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_releases(values: tuple[bool, ...]) -> tuple[bool, ...]:
        if len(values) != 12:
            raise ValueError("As vinculações da barra devem possuir doze graus de liberdade.")
        return tuple(bool(value) for value in values)

    def update_member_releases(self, name: str, releases: tuple[bool, ...]) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        normalized = self._member_releases(releases)
        current_percent = self.bars[name].rotation_flexibility_percent
        rotation_percent = tuple(
            0 if normalized[index] else min(99, current_percent[position])
            for position, index in enumerate((6, 7, 8, 9, 10, 11))
        )
        self.bars[name] = replace(
            self.bars[name],
            releases=normalized,
            rotation_flexibility_percent=rotation_percent,
        )
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_rotation_flexibility_percent(values: tuple[int, ...]) -> tuple[int, ...]:
        if len(values) != 6:
            raise ValueError("Os percentuais de flexibilização devem possuir seis valores.")
        normalized = tuple(values)
        if any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 99
               for value in normalized):
            raise ValueError("Os percentuais de flexibilização devem ser inteiros entre 0 e 99.")
        return normalized

    def update_member_rotation_flexibility_percent(self, name: str, percent: tuple[int, ...]) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        values = self._member_rotation_flexibility_percent(percent)
        self.bars[name] = replace(self.bars[name], rotation_flexibility_percent=values)
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_solid_face_offsets(values: tuple[float, ...]) -> tuple[float, float]:
        if len(values) != 2:
            raise ValueError("Os deslocamentos das faces sólidas devem possuir dois valores.")
        offsets = tuple(float(value) for value in values)
        if not all(math.isfinite(value) for value in offsets):
            raise ValueError("Os deslocamentos das faces sólidas devem ser números finitos.")
        return offsets  # type: ignore[return-value]

    def update_member_solid_face_offsets(self, name: str, offsets: tuple[float, ...]) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(
            self.bars[name], solid_face_offsets=self._member_solid_face_offsets(offsets),
        )
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_solid_face_angles(values: tuple[float, ...]) -> tuple[float, float, float, float]:
        if len(values) != 4:
            raise ValueError("As inclinações das faces sólidas devem possuir quatro valores.")
        angles = tuple(float(value) for value in values)
        if not all(math.isfinite(value) and abs(value) <= 89.9 for value in angles):
            raise ValueError("As inclinações das faces sólidas devem estar entre -89,9° e 89,9°.")
        return angles  # type: ignore[return-value]

    def update_member_solid_face_angles(self, name: str, angles: tuple[float, ...]) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(
            self.bars[name], solid_face_angles=self._member_solid_face_angles(angles),
        )
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_solid_section_offsets(values: tuple[float, ...]) -> tuple[float, float]:
        if len(values) != 2:
            raise ValueError("Os deslocamentos da seção sólida devem possuir dois valores.")
        offsets = tuple(float(value) for value in values)
        if not all(math.isfinite(value) for value in offsets):
            raise ValueError("Os deslocamentos da seção sólida devem ser números finitos.")
        return offsets  # type: ignore[return-value]

    def update_member_solid_section_offsets(
        self, name: str, offsets: tuple[float, ...],
    ) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(
            self.bars[name],
            solid_section_offsets=self._member_solid_section_offsets(offsets),
        )
        self._touch()
        return self.bars[name]

    @staticmethod
    def _member_color(value: str) -> str:
        if not isinstance(value, str) or len(value) != 7 or value[0] != "#":
            raise ValueError("A cor da barra deve estar no formato hexadecimal #RRGGBB.")
        try:
            int(value[1:], 16)
        except ValueError as error:
            raise ValueError("A cor da barra deve estar no formato hexadecimal #RRGGBB.") from error
        return value.lower()

    def update_member_color(self, name: str, color: str) -> Bar:
        if name not in self.bars:
            raise EntityNotFoundError(f"Barra '{name}' não encontrado.")
        self.bars[name] = replace(self.bars[name], color=self._member_color(color))
        self._touch()
        return self.bars[name]

    @staticmethod
    def _action_group_data(group: ActionGroup) -> ActionGroup:
        name = group.name.strip()
        if not name:
            raise ValueError("Informe o nome do grupo de ações.")
        actions: list[ActionDefinition] = []
        names: set[str] = set()
        abbreviations: set[str] = set()
        for action in group.actions:
            action_name = action.name.strip()
            abbreviation = action.abbreviation.strip()
            if not action_name:
                raise ValueError("Informe o nome de todas as ações.")
            if not abbreviation:
                raise ValueError("Informe a sigla de todas as ações.")
            name_key = action_name.casefold()
            abbreviation_key = abbreviation.casefold()
            if name_key in names:
                raise ValueError(f"Já existe uma ação chamada '{action_name}' neste grupo.")
            if abbreviation_key in abbreviations:
                raise ValueError(f"Já existe uma ação com a sigla '{abbreviation}'.")
            names.add(name_key)
            abbreviations.add(abbreviation_key)
            actions.append(ActionDefinition(action_name, abbreviation))
        return ActionGroup(name, tuple(actions))

    def add_action_group(self, group: ActionGroup) -> ActionGroup:
        group = self._action_group_data(group)
        if group.name in self.action_groups:
            raise ValueError(f"Já existe um grupo de ações chamado '{group.name}'.")
        self.action_groups[group.name] = group
        self._touch()
        return group

    def set_selected_action_group(self, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Informe o grupo de ações selecionado.")
        self.selected_action_group = name
        self._touch()
        return name

    def set_action_group_alias(self, template_name: str, group_name: str) -> None:
        template_name = template_name.strip()
        group_name = group_name.strip()
        if not template_name or not group_name:
            raise ValueError("Informe os nomes do template e do grupo de ações.")
        self.action_group_aliases[template_name] = group_name
        self._touch()

    def update_action_group(self, old_name: str, group: ActionGroup) -> ActionGroup:
        if old_name not in self.action_groups:
            raise ValueError(f"Grupo de ações '{old_name}' não encontrado.")
        group = self._action_group_data(group)
        if group.name != old_name and group.name in self.action_groups:
            raise ValueError(f"Já existe um grupo de ações chamado '{group.name}'.")
        del self.action_groups[old_name]
        self.action_groups[group.name] = group
        self.action_group_aliases = {
            template: group.name if group_name == old_name else group_name
            for template, group_name in self.action_group_aliases.items()
        }
        if self.selected_action_group == old_name:
            self.selected_action_group = group.name
        self._touch()
        return group

    def remove_action_group(self, name: str) -> None:
        if self.action_groups.pop(name, None) is not None:
            self.action_group_aliases = {
                template: group
                for template, group in self.action_group_aliases.items()
                if group != name
            }
            if self.selected_action_group == name:
                self.selected_action_group = "PP+AP+AV"
            self._touch()

    def clear(self) -> None:
        self.plates.clear()
        self.references.clear()
        self.import_metadata.clear()
        self.detailing_data.clear()
        self.memorial_pdfs = ()
        self.memorial_key = None
        self.nodes.clear(); self.bars.clear(); self.rigid_bars.clear(); self.axes = {axis: () for axis in ("X", "Y", "Z")}
        self.actions.clear(); self.action_groups.clear()
        self.action_group_aliases.clear()
        self.load_cases.clear(); self.load_combinations.clear(); self.combination_groups_initialized.clear(); self.analysis_results.clear(); self.verification_results.clear()
        self.selected_action_group = "PP+AP+AV"
        self.scene_views = {"Completo": set()}
        self.scene_view_hidden_rigid_bars = {"Completo": set()}
        self.scene_view_hidden_plates = {"Completo": set()}
        self.active_scene_view = "Completo"
        self.scene_visibility = dict(SCENE_VISIBILITY_DEFAULTS)
        self.view_revision += 1
        self._touch()
