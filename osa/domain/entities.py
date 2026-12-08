"""Entidades puras do domínio estrutural.

Este módulo não depende de Qt, VTK, PyVista ou PyNite.
"""

from __future__ import annotations

from collections.abc import MutableMapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Support:
    dx: bool = False
    dy: bool = False
    dz: bool = False
    rx: bool = False
    ry: bool = False
    rz: bool = False

    @classmethod
    def from_tuple(cls, values: tuple[bool, ...]) -> Support:
        if len(values) != 6:
            raise ValueError("Uma restrição deve possuir seis graus de liberdade.")
        return cls(*(bool(value) for value in values))

    def as_tuple(self) -> tuple[bool, bool, bool, bool, bool, bool]:
        return self.dx, self.dy, self.dz, self.rx, self.ry, self.rz


@dataclass(frozen=True, slots=True)
class Node:
    name: str
    x: float
    y: float
    z: float
    supports: tuple[bool, bool, bool, bool, bool, bool] = (False,) * 6
    # Translational stiffnesses use kN/m; rotational stiffnesses use kN·m/rad.
    support_stiffness: tuple[float, float, float, float, float, float] = (0.0,) * 6
    component: NodeComponentAssignment | None = None
    # Direction of support springs: '-' and '+' are unilateral; '=' is bilateral.
    support_directions: tuple[str, str, str, str, str, str] = ("=",) * 6

    @property
    def support(self) -> Support:
        return Support.from_tuple(self.supports)


@dataclass(frozen=True, slots=True)
class NodeComponentAssignment:
    """A component instance attached to a node, with component-owned parameters."""

    component_id: str
    parameters: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class NodeComponentDefinition:
    """Metadata used by future node-component implementations and the UI."""

    component_id: str
    name: str
    interacts_with_model: bool = False
    has_3d_representation: bool = False
    parametric: bool = False
    parameters: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class DetailEndCut:
    """A detailing-only end cut defined by one or more oriented planes."""

    identifier: str
    point: tuple[float, float, float]
    normal: tuple[float, float, float]
    reference_label: str
    planes: tuple[
        tuple[tuple[float, float, float], tuple[float, float, float]], ...
    ] = ()


@dataclass(frozen=True, slots=True)
class ReferenceAxis:
    """A named reference line at a value on its global coordinate axis."""

    label: str
    value: float


@dataclass(frozen=True, slots=True)
class Member:
    name: str
    start_node: str
    end_node: str
    tension_only: bool = field(default=False, kw_only=True)
    material: str = "Indefinido"
    material_values: tuple[float, ...] = (200000000.0, 76900000.0, 0.30, 78.5, 250.0, 400.0)
    section: str = ""
    profile: str = ""
    section_geometry: tuple[tuple[str, float], ...] = ()
    # Espelhamento visual e geométrico da seção em torno do eixo local Z.
    section_mirrored: bool = False
    rotation: int | float = 0
    releases: tuple[bool, ...] = (False,) * 12
    color: str = "#6e7781"
    # Distâncias visuais, em metros, entre os nós analíticos e as faces
    # sólidas nas extremidades A e B. Não participam do modelo do solver.
    solid_face_offsets: tuple[float, float] = (0.0, 0.0)
    # Deslocamento visual da seção sólida no plano local Y/Z. Não participa
    # do modelo analítico nem altera a posição dos nós da barra.
    solid_section_offsets: tuple[float, float] = (0.0, 0.0)
    # Inclinação visual das faces A/B nas direções dos eixos locais Y/Z,
    # em graus, medida a partir do corte perpendicular ao eixo da barra.
    solid_face_angles: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    # Percentuais de flexibilização das rotações locais Rxa/Rxb, Rya/Ryb e
    # Rza/Rzb. Zero indica vínculo rígido; de 1% a 99% reduz a rigidez efetiva
    # por uma mola rotacional equivalente; 100% libera a rotação.
    rotation_flexibility_percent: tuple[int, int, int, int, int, int] = (0,) * 6
    # Overrides used only by member verification, in native units: lengths in
    # metres and Ct/Cb dimensionless. Missing entries retain automatic values.
    calculation_property_overrides: tuple[tuple[str, float], ...] = ()
    # References to solids subtracted from this member in detailing only.
    detail_subtractions: tuple[tuple[str, str], ...] = ()
    # Face-plane cuts that remove one protruding end, only in detailing.
    detail_end_cuts: tuple[DetailEndCut, ...] = ()

    def geometry_dict(self) -> dict[str, float]:
        return dict(self.section_geometry)


@dataclass(frozen=True, slots=True)
class RigidBar:
    """Idealized rigid connection between two existing nodes."""

    name: str
    start_node: str
    end_node: str


@dataclass(frozen=True, slots=True)
class Plate:
    """Contorno geométrico de uma placa, em metros."""

    name: str
    contour: tuple[tuple[float, float, float], ...]
    supports: tuple[tuple[str, str], ...] = ()
    color: str = "#6e7781"
    thickness_mm: float = 100.0
    material: str = "Concreto C30"
    # Deslocamento visual em metros ao longo da normal global orientada do plano.
    positioning_displacement: float = 0.0
    # Só afetam a geometria exibida no detalhamento; a análise usa plate.contour.
    # Itens: barra de contorno ou "Aresta N", deslocamento (mm), inclinação (graus).
    edge_positioning: tuple[tuple[str, float, float], ...] = ()
    # References to solids subtracted from this plate in detailing only.
    detail_subtractions: tuple[tuple[str, str], ...] = ()
    # Global translational restraints applied over the full plate surface.
    restrictions: tuple[bool, bool, bool] = (False, False, False)
    # Distributed spring coefficients in kN/m³ (foundation modulus).
    restriction_stiffness: tuple[float, float, float] = (0.0, 0.0, 0.0)
    # Global displacement direction: negative, bilateral, or positive.
    restriction_directions: tuple[str, str, str] = ("=", "=", "=")
    # Structural node identity at every contour vertex, in contour order.
    vertex_nodes: tuple[str, ...] = ()
    # Sparse contour-edge overrides: free, supported, fixed. Missing = legacy fixed.
    edge_connections: tuple[tuple[int, str], ...] = ()
    # Independent plate-to-plate interface; missing overrides preserve legacy continuity.
    edge_plate_connections: tuple[tuple[int, str], ...] = ()


# Compatibilidade pública com o nome utilizado até agora.
Bar = Member


@dataclass(frozen=True, slots=True)
class Material:
    name: str
    kind: str
    elastic_modulus: float
    shear_modulus: float
    poisson_ratio: float
    density: float


@dataclass(frozen=True, slots=True)
class Section:
    name: str
    material_kind: str
    family: str
    parameters: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True, slots=True)
class Action:
    name: str
    kind: str
    target: str
    components: tuple[float, ...]
    load_case: str


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """Nome legível e sigla usada nas combinações de ações."""

    name: str
    abbreviation: str


@dataclass(frozen=True, slots=True)
class ActionGroup:
    """Conjunto nomeado de ações disponíveis para um modelo."""

    name: str
    actions: tuple[ActionDefinition, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadCase:
    name: str
    actions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadCombination:
    name: str
    factors: tuple[tuple[str, float], ...] = ()
    factors_2: tuple[tuple[str, float], ...] = ()
    factors_3: tuple[tuple[str, float], ...] = ()
    active_actions: tuple[str, ...] | None = None
    action_group: str | None = None
    limit_state: str = "CAR"


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    model_revision: int
    load_reference: str
    node_results: MutableMapping[str, Any] = field(default_factory=dict)
    member_results: MutableMapping[str, Any] = field(default_factory=dict)
    plate_results: MutableMapping[str, Any] = field(default_factory=dict)
