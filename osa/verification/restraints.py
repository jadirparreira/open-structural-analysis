"""Estimate unbraced lengths from connected, collinear members and restraints.

The geometric rule used here is intentionally simple: a connected transverse
bar is treated as a restraint in the local direction of its axis. The bar
chain being checked may continue through collinear members outside its
verification group; a point interrupts only the direction it restrains.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from math import inf, radians, sin, sqrt

import numpy as np

from osa.domain.member_axes import member_basis
from osa.sections import calculate_section_properties
from osa.verification.calculation_properties import calculation_property

_GEOMETRY_TOL = 1e-8
_DEFAULT_MIN_BRACE_ANGLE_DEGREES = 30.0


@dataclass
class RestraintLengths:
    lengths_m: dict[str, float]
    modes: dict[str, dict]
    issues: tuple[str, ...]
    notes: tuple[str, ...]

    def memory(self) -> dict:
        return {"modes": self.modes, "issues": self.issues, "notes": self.notes}


def restraint_lengths(model, element, results, properties, cb=1.0) -> RestraintLengths:
    """Share restraint lengths between checks and the calculation memorial."""
    results = tuple(results)
    min_brace_angle = float(getattr(
        model, "minimum_bar_restraint_angle_degrees", _DEFAULT_MIN_BRACE_ANGLE_DEGREES,
    ))
    min_brace_angle = min(90.0, max(1.0, min_brace_angle))
    token = (
        model.revision, getattr(model, "calculation_properties_revision", 0),
        tuple(id(result) for result in results), min_brace_angle,
    )
    cache = getattr(model, "_restraint_lengths_cache", None)
    if cache is None or cache["token"] != token:
        cache = {"token": token, "results": results, "lengths": {}}
        model._restraint_lengths_cache = cache
    key = (tuple(sorted(element.member_names)), tuple(sorted(properties.items())), cb)
    if key not in cache["lengths"]:
        topology = MemberChainRestraints(model, min_brace_angle)
        automatic = LargerSectionRestraints(topology).lengths(element)
        lengths = dict(automatic.lengths_m)
        modes = dict(automatic.modes)
        notes = list(automatic.notes)
        overrides = {}
        for name in ("Ly", "Lz", "Lt", "Lb"):
            override = calculation_property(model, element, name, None)
            overrides[name] = override
            if override is None:
                continue
            lengths[name] = override
            modes[name] = {
                **modes[name], "length_m": override, "automatic_length_m": automatic.lengths_m[name],
                "manual_override": True,
            }
            notes.append(f"{name} definido manualmente pelo usuário: {override:g} m.")
        if overrides["Ly"] is not None and overrides["Lb"] is None:
            lengths["Lb"] = lengths["Ly"]
            modes["Lb"] = {**modes["Ly"], "source_mode": "Ly", "inherited_override": True}
            notes.append("Lb acompanha o valor manual de Ly; a localização do trecho não foi definida.")
        cache["lengths"][key] = RestraintLengths(
            lengths, modes, automatic.issues, tuple(notes),
        )
    return cache["lengths"][key]


class MemberChainRestraints:
    """Find directional restraint points along a connected member chain.

    For Ly/Lz, a directly connected bar counts as a directional restraint
    when its angle to the verified member axis is at least the configured
    minimum. The rule is topological/geometric and does not
    assess brace strength, stiffness, connection capacity, or anchorage.
    """

    def __init__(self, model, min_brace_angle_degrees: float = _DEFAULT_MIN_BRACE_ANGLE_DEGREES) -> None:
        self.model = model
        self._min_brace_angle_degrees = min(90.0, max(1.0, min_brace_angle_degrees))
        self._min_brace_direction_component = sin(radians(self._min_brace_angle_degrees))

    @staticmethod
    def _point(node) -> np.ndarray:
        return np.array((node.x, node.y, node.z), dtype=float)

    @staticmethod
    def _node_position(node, origin: np.ndarray, axis: np.ndarray) -> float:
        return float((MemberChainRestraints._point(node) - origin) @ axis)

    def _basis_compatible(self, basis, reference, length: float) -> bool:
        """Allow only the direction uncertainty caused by rounded node positions."""
        tolerance = max(_GEOMETRY_TOL, self.model.node_rounding_tolerance)
        reference_length = getattr(self, "_reference_length", length)
        if min(length, reference_length) <= 2 * tolerance:
            return all(abs(float(np.asarray(a) @ np.asarray(b))) >= 1 - _GEOMETRY_TOL
                       for a, b in zip(basis, reference))
        sine_bound = 2 * tolerance / length + 2 * tolerance / reference_length
        if sine_bound >= 1.0:
            return all(abs(float(np.asarray(a) @ np.asarray(b))) >= 1 - _GEOMETRY_TOL
                       for a, b in zip(basis, reference))
        minimum_dot = min(1 - _GEOMETRY_TOL, sqrt(max(0.0, 1 - sine_bound**2)))
        return all(abs(float(np.asarray(a) @ np.asarray(b))) >= minimum_dot
                   for a, b in zip(basis, reference))

    def _line_tolerance(self, delta) -> float:
        return max(self.model.node_rounding_tolerance, _GEOMETRY_TOL * max(1.0, np.linalg.norm(delta)))

    def _element_chain(self, element):
        """Validate that the verified members form one straight, joined line."""
        bars = [self.model.bars[name] for name in sorted(element.member_names)]
        if not bars or len(bars) != len(element.member_names):
            raise ValueError("elemento sem barras")
        first = bars[0]
        start = self.model.nodes[first.start_node]
        end = self.model.nodes[first.end_node]
        basis = member_basis(start, end, first.rotation)
        if basis is None:
            raise ValueError("elemento com comprimento nulo")
        # A short first segment can magnify coordinate rounding. Use the
        # longest span of the group as the reference, as grouping itself does.
        nodes = [self.model.nodes[name] for bar in bars for name in (bar.start_node, bar.end_node)]
        ref_start, ref_end = max(
            ((a, b) for index, a in enumerate(nodes) for b in nodes[index + 1:]),
            key=lambda pair: np.linalg.norm(self._point(pair[1]) - self._point(pair[0])),
        )
        if float((self._point(ref_end) - self._point(ref_start)) @ np.asarray(basis[0])) < 0:
            ref_start, ref_end = ref_end, ref_start
        basis = member_basis(ref_start, ref_end, first.rotation)
        self._reference_length = float(np.linalg.norm(self._point(ref_end) - self._point(ref_start)))
        axis = np.asarray(basis[0], dtype=float)
        origin = self._point(ref_start)
        bounds = []
        member_nodes = set()
        for bar in bars:
            other_basis = member_basis(
                self.model.nodes[bar.start_node], self.model.nodes[bar.end_node], bar.rotation,
            )
            if other_basis is None:
                raise ValueError("elemento com comprimento nulo")
            bar_length = float(np.linalg.norm(
                self._point(self.model.nodes[bar.end_node]) - self._point(self.model.nodes[bar.start_node])
            ))
            if not self._basis_compatible(other_basis, basis, bar_length):
                raise ValueError("grupo com eixos locais incompatíveis")
            stations = []
            for name in (bar.start_node, bar.end_node):
                node = self.model.nodes[name]
                delta = self._point(node) - origin
                station = float(delta @ axis)
                if np.linalg.norm(delta - station * axis) > self._line_tolerance(delta):
                    raise ValueError("grupo de verificação não colinear")
                stations.append(station)
                member_nodes.add(name)
            bounds.append(sorted(stations))
        bounds.sort()
        lo, hi = bounds[0]
        for left, right in bounds[1:]:
            if abs(left - hi) > _GEOMETRY_TOL:
                raise ValueError("grupo com lacunas ou barras sobrepostas")
            hi = right
        target_interval = (lo, hi)
        return bars, basis, origin, target_interval

    def _connected_collinear_chain(self, element, basis, origin):
        """Expand the verified line through connected bars outside its group."""
        axis = np.asarray(basis[0], dtype=float)
        eligible = {}
        bounds_by_bar = {}
        nodes_by_bar = {}

        for name, bar in self.model.bars.items():
            other_basis = member_basis(
                self.model.nodes[bar.start_node], self.model.nodes[bar.end_node], bar.rotation,
            )
            if other_basis is None:
                continue
            bar_length = float(np.linalg.norm(
                self._point(self.model.nodes[bar.end_node]) - self._point(self.model.nodes[bar.start_node])
            ))
            if not self._basis_compatible(other_basis, basis, bar_length):
                continue
            names = (bar.start_node, bar.end_node)
            stations = []
            collinear = True
            for node_name in names:
                delta = self._point(self.model.nodes[node_name]) - origin
                station = float(delta @ axis)
                if np.linalg.norm(delta - station * axis) > self._line_tolerance(delta):
                    collinear = False
                    break
                stations.append(station)
            if not collinear:
                continue
            eligible[name] = bar
            bounds_by_bar[name] = tuple(sorted(stations))
            nodes_by_bar[name] = names

        target_names = set(element.member_names)
        if not target_names.issubset(eligible):
            raise ValueError("não foi possível localizar as barras do elemento na cadeia")

        bars_at_node: dict[str, list[str]] = {}
        for name, node_names in nodes_by_bar.items():
            for node_name in node_names:
                bars_at_node.setdefault(node_name, []).append(name)

        component = set()
        pending = list(target_names)
        while pending:
            name = pending.pop()
            if name in component:
                continue
            component.add(name)
            for node_name in nodes_by_bar[name]:
                pending.extend(bars_at_node.get(node_name, ()))

        intervals = [bounds_by_bar[name] for name in component]
        intervals.sort()
        lo, hi = intervals[0]
        for left, right in intervals[1:]:
            if left > hi + _GEOMETRY_TOL:
                raise ValueError("cadeia colinear conectada possui uma lacuna")
            hi = max(hi, right)

        stations = {}
        for name in component:
            for node_name in nodes_by_bar[name]:
                node = self.model.nodes[node_name]
                stations[node_name] = min(
                    hi - lo,
                    max(0.0, self._node_position(node, origin, axis) - lo),
                )
        target_positions = [
            value - lo
            for name in target_names
            for value in bounds_by_bar[name]
        ]
        target_interval = (min(target_positions), max(target_positions))
        return (
            [eligible[name] for name in component],
            stations,
            hi - lo,
            target_interval,
            component,
        )

    @staticmethod
    def _mode(stations, length, target_interval, restraints, mode_name: str) -> dict:
        """Return the longest uninterrupted interval overlapping the target."""
        accepted = {
            node: data for node, data in restraints.items()
            if _GEOMETRY_TOL < data["position_m"] < length - _GEOMETRY_TOL
        }
        points = sorted({0.0, length, *(data["position_m"] for data in accepted.values())})
        gaps = [
            (left, right) for left, right in pairwise(points)
            if right - left > _GEOMETRY_TOL
            and right > target_interval[0] + _GEOMETRY_TOL
            and left < target_interval[1] - _GEOMETRY_TOL
        ]
        governing = max(gaps, key=lambda item: item[1] - item[0], default=target_interval)
        endpoints = [
            any(abs(data["position_m"] - position) <= _GEOMETRY_TOL for data in accepted.values())
            for position in target_interval
        ]
        return {
            "length_m": governing[1] - governing[0],
            "governing_interval_m": governing,
            "endpoints_restrained": all(endpoints),
            "compression_supported": all(endpoints),
            "boundary_condition": "intervalo_geométrico",
            "points": [
                {
                    "node": node,
                    "position_m": position,
                    "stiffness": inf if node in accepted else 0.0,
                    "accepted": node in accepted,
                    "required_stiffness": 0.0,
                    "reason": accepted[node]["reason"] if node in accepted
                    else "sem travamento identificado neste eixo",
                }
                for node, position in sorted(
                    stations.items(), key=lambda item: (item[1], item[0]),
                )
            ],
        }

    def lengths(self, element) -> RestraintLengths:
        _bars, basis, origin, _element_interval = self._element_chain(element)
        _axis, local_y, local_z = (np.asarray(vector, dtype=float) for vector in basis)
        _chain_bars, stations, length, target_interval, component_names = (
            self._connected_collinear_chain(element, basis, origin)
        )

        # A flexural mode about one transverse axis deflects in the other
        # transverse direction: Ly corresponds to local-z translation and
        # Lz to local-y translation.
        mode_specs = {
            "Ly": (local_z, 0, 2),
            "Lz": (local_y, 0, 1),
        }
        restraints: dict[str, dict[str, dict]] = {"Ly": {}, "Lz": {}}
        for mode, (direction, support_offset, _connection_dof) in mode_specs.items():
            for node_name, position in stations.items():
                node = self.model.nodes[node_name]
                if self._direction_locked(node, direction, support_offset):
                    restraints[mode][node_name] = {
                        "position_m": position,
                        "accepted": True,
                        "reason": "apoio nodal rígido explícito",
                    }

        for node_name, position in stations.items():
            for bar_name, brace in self.model.bars.items():
                if bar_name in component_names or node_name not in (brace.start_node, brace.end_node):
                    continue
                brace_basis = member_basis(
                    self.model.nodes[brace.start_node],
                    self.model.nodes[brace.end_node],
                    brace.rotation,
                )
                if brace_basis is None:
                    continue
                brace_axis = np.asarray(brace_basis[0], dtype=float)
                for mode, (direction, _offset, _dof) in mode_specs.items():
                    component = abs(float(brace_axis @ direction))
                    if component + _GEOMETRY_TOL < self._min_brace_direction_component:
                        continue
                    restraints[mode][node_name] = {
                        "position_m": position,
                        "accepted": True,
                        "reason": (
                            f"barra diagonal conectada ({bar_name}); componente local "
                            f"{component:.2f}"
                        ),
                    }

        modes = {
            mode: self._mode(stations, length, target_interval, restraints[mode], mode)
            for mode in ("Ly", "Lz")
        }

        # Lb follows the Ly interval as the current OSA convention. Lt is
        # conservatively governed by the shorter of the Ly and Lz intervals.
        modes["Lb"] = {**modes["Ly"], "source_mode": "Ly"}
        torsional_source = min(
            ("Ly", "Lz"), key=lambda mode: modes[mode]["length_m"],
        )
        modes["Lt"] = {**modes[torsional_source], "source_mode": torsional_source}

        notes = (
            "Comprimentos calculados percorrendo barras colineares conectadas, mesmo fora do grupo de verificação.",
            f"Barra conectada conta como travamento direcional quando atende ao ângulo mínimo de {self._min_brace_angle_degrees:g}°; o nó não divide os outros comprimentos.",
            "A regra é geométrica e simplificada: não verifica rigidez ou resistência da barra de travamento, ligações, ancoragens nem a contenção da mesa comprimida.",
            "Lb usa provisoriamente o intervalo de contenção na direção local z, associado a Ly.",
            "Lt é o menor entre Ly e Lz, governado pelo modo mais curto.",
        )
        return RestraintLengths(
            {mode: data["length_m"] for mode, data in modes.items()},
            modes,
            (),
            notes,
        )

    @staticmethod
    def _direction_locked(node, direction, offset: int) -> bool:
        """Whether all components of a local direction have rigid support."""
        for index, component in enumerate(direction):
            if abs(float(component)) <= _GEOMETRY_TOL:
                continue
            dof = offset + index
            if not node.supports[dof] or float(node.support_stiffness[dof]) > 0.0:
                return False
        return True


class LargerSectionRestraints:
    """Apply geometric restraints plus a 20% gross-area cross-restraint rule."""

    _AREA_RATIO = 1.20

    def __init__(self, topology: MemberChainRestraints) -> None:
        self.topology = topology
        self.model = topology.model
        self._area_cache: dict[str, float | None] = {}

    def _area_mm2(self, member) -> float | None:
        if member.name in self._area_cache:
            return self._area_cache[member.name]
        if not member.section or not member.section_geometry:
            self._area_cache[member.name] = None
            return None
        try:
            area = calculate_section_properties(
                member.section,
                member.geometry_dict(),
                7850.0,
                mirror_z=member.section_mirrored,
            ).area_mm2
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            area = None
        self._area_cache[member.name] = area
        return area

    def lengths(self, element) -> RestraintLengths:
        base = self.topology.lengths(element)
        _bars, basis, origin, _element_interval = self.topology._element_chain(element)
        _chain_bars, stations, length, target_interval, chain_names = (
            self.topology._connected_collinear_chain(element, basis, origin)
        )
        target_areas = [
            self._area_mm2(self.model.bars[name]) for name in element.member_names
        ]
        # If the checked section cannot be determined completely, retain A only.
        if not target_areas or any(area is None for area in target_areas):
            return base
        required_area = max(target_areas) * self._AREA_RATIO

        local_y, local_z = (np.asarray(vector, dtype=float) for vector in basis[1:3])
        directions = {"Ly": local_z, "Lz": local_y}
        restraints = {
            mode: {
                point["node"]: {
                    "position_m": point["position_m"],
                    "reason": point["reason"],
                }
                for point in base.modes[mode]["points"]
                if point["accepted"]
            }
            for mode in ("Ly", "Lz")
        }

        for node_name, position in stations.items():
            for brace_name, brace in self.model.bars.items():
                if brace_name in chain_names or node_name not in (brace.start_node, brace.end_node):
                    continue
                brace_area = self._area_mm2(brace)
                if brace_area is None or brace_area + 1e-9 < required_area:
                    continue
                brace_basis = member_basis(
                    self.model.nodes[brace.start_node],
                    self.model.nodes[brace.end_node],
                    brace.rotation,
                )
                if brace_basis is None:
                    continue
                brace_axis = np.asarray(brace_basis[0], dtype=float)
                qualifies = {
                    mode: abs(float(brace_axis @ direction)) + _GEOMETRY_TOL
                    >= self.topology._min_brace_direction_component
                    for mode, direction in directions.items()
                }
                for source_mode, target_mode in (("Ly", "Lz"), ("Lz", "Ly")):
                    if qualifies[source_mode] and not qualifies[target_mode]:
                        restraints[target_mode][node_name] = {
                            "position_m": position,
                            "reason": (
                                f"barra conectada ({brace_name}) com área transversal "
                                f"≥ {self._AREA_RATIO:.0%} da barra verificada; "
                                f"travamento cruzado a partir de {source_mode}"
                            ),
                        }

        modes = {
            mode: self.topology._mode(
                stations, length, target_interval, restraints[mode], mode,
            )
            for mode in ("Ly", "Lz")
        }
        modes["Lb"] = {**modes["Ly"], "source_mode": "Ly"}
        torsional_source = min(("Ly", "Lz"), key=lambda name: modes[name]["length_m"])
        modes["Lt"] = {**modes[torsional_source], "source_mode": torsional_source}
        notes = (
            "Uma barra conectada que qualifique geometricamente para um eixo também promove travamento no eixo transversal quando sua área bruta é pelo menos 20% maior que a maior área das barras verificadas.",
            "A comparação usa área bruta da seção e não comprova rigidez, resistência, ligação ou ancoragem da contenção.",
            "Lb usa provisoriamente o intervalo de contenção na direção local z, associado a Ly.",
            "Lt é o menor entre Ly e Lz.",
        )
        return RestraintLengths(
            {mode: data["length_m"] for mode, data in modes.items()}, modes, base.issues, notes,
        )
