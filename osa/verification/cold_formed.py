"""NBR 14762:2010, direct strength checks for the built-in formed profiles."""

from itertools import pairwise
from math import inf, isfinite, pi, sqrt

import numpy as np
from scipy.linalg import eigh
from scipy.sparse.linalg import ArpackNoConvergence

from osa.domain.member_axes import member_basis
from osa.verification.calculation_properties import calculation_property
from osa.verification.cold_formed_buckling import LIPPED, critical_loads, section
from osa.verification.cold_formed_effective import (
    WidthMethodLimit,
    distortional_exempt,
    effective_modulus,
    effective_properties,
    section_factor,
    tabulated_local_stress,
)
from osa.verification.cold_formed_panel import PanelRestraint
from osa.verification.cold_formed_resistance import (
    distortional_compression_resistance,
    distortional_critical_stress,
    global_compression_resistance,
    web_shear_resistance,
)
from osa.verification.cold_formed_tension import tension_resistance
from osa.verification.restraints import MemberChainRestraints, restraint_lengths

CHECKS = (
    ("axial_tension", "Tração axial", "9.6", "Nt_Rd_kn"),
    ("axial_compression", "Compressão axial", "C.3", "Nc_Rd_kn"),
    ("flexion_y", "Flexão em y", "C.4", "Mrd_kn_cm"),
    ("flexion_z", "Flexão em z", "C.4", "Mrd_z_kn_cm"),
    ("shear_y", "Cortante em y", "9.8.3", "Vrd_y_kn"),
    ("shear_z", "Cortante em z", "9.8.3", "Vrd_z_kn"),
    ("flexao_obliqua", "Flexão oblíqua", "9.9", None),
    ("flexotracao", "Flexotração", "9.9", None),
    ("flexocompressao", "Flexocompressão", "9.9", None),
    ("moment_shear", "Momento e cortante", "9.8.4", None),
    ("width_thickness", "Relação largura/espessura", "9.1.2", None),
    ("slenderness", "Limitação do índice de esbeltez", "9.6.3 / 9.7.4", None),
)
SUPPLEMENTAL_CHECKS = frozenset({"width_thickness", "slenderness"})
METHODS = {"MLE": "Largura efetiva", "MSE": "Seção efetiva", "MRD": "Resistência direta"}
RULES = {key: (label, clause, resistance) for key, label, clause, resistance in CHECKS}


def _local(nominal, elastic):
    if elastic is None:
        return nominal
    ratio = (elastic / nominal) ** 0.4
    return nominal if sqrt(nominal / elastic) <= 0.776 else nominal * ratio * (1 - 0.15 * ratio)


def _bending_global(slenderness):
    if slenderness <= 0.6:
        return 1.0
    if slenderness < 1.336:
        return 1.11 * (1 - 0.278 * slenderness**2)
    return 1 / slenderness**2


def _euler(e, inertia, length):
    return pi**2 * e * inertia / length**2 if length else inf


def _formed_cb_from_diagram(model, element, result, restraints, cap, axis):
    """Calculate NBR 14762 Cb over the governing unbraced interval.

    The verification currently uses one governing Lb per element. Match its
    interval and section-axis moment diagram; when the interval cannot be
    located or covered, use the normative conservative value 1.0.
    """
    mode = restraints.modes["Lb"]
    if mode.get("manual_override") or mode.get("inherited_override"):
        return 1.0
    interval = mode.get("governing_interval_m")
    if not interval or cap._cb_formula_kind(axis) is None:
        return 1.0
    lo, hi = (float(value) for value in interval)
    if not isfinite(lo) or not isfinite(hi) or hi <= lo:
        return 1.0

    try:
        topology = MemberChainRestraints(
            model,
            getattr(model, "minimum_bar_restraint_angle_degrees", 30.0),
        )
        _target_bars, basis, origin, _ = topology._element_chain(element)
        chain, stations, chain_length, _target_interval, _component = (
            topology._connected_collinear_chain(element, basis, origin)
        )
        interval_tolerance = 1e-6
        for position in (lo, hi):
            if min(abs(position), abs(position - chain_length)) > interval_tolerance:
                continue
            terminal_position = 0.0 if abs(position) <= interval_tolerance else chain_length
            terminal_nodes = [
                name for name, station in stations.items()
                if abs(station - terminal_position) <= interval_tolerance
            ]
            for node_name in terminal_nodes:
                node = model.nodes[node_name]
                if any(node.supports):
                    continue
                attached_bars = [
                    bar for bar in model.bars.values()
                    if node_name in (bar.start_node, bar.end_node)
                ]
                rigid_bars = getattr(model, "rigid_bars", {})
                rigid_bars = rigid_bars.values() if isinstance(rigid_bars, dict) else rigid_bars
                has_rigid_connection = any(
                    node_name in (bar.start_node, bar.end_node) for bar in rigid_bars
                )
                if len(attached_bars) == 1 and not has_rigid_connection:
                    # NBR 14762:2010, 9.8.2.2: a cantilever with a free,
                    # laterally unrestrained end uses Cb = 1.0.
                    return 1.0
        curve = []
        coverage = []
        for bar in chain:
            start = stations[bar.start_node]
            end = stations[bar.end_node]
            left, right = sorted((start, end))
            if right <= lo or left >= hi:
                continue
            bar_basis = member_basis(
                model.nodes[bar.start_node], model.nodes[bar.end_node], bar.rotation,
            )
            bar_length = float(np.linalg.norm(
                topology._point(model.nodes[bar.end_node])
                - topology._point(model.nodes[bar.start_node])
            ))
            if bar_basis is None or not topology._basis_compatible(
                bar_basis, basis, bar_length, preserve_sense=True,
            ):
                return 1.0
            samples = result.member_results.get(bar.name, {}).get("samples", ())
            values = sorted(
                (
                    (float(sample["x"]), sample)
                    for sample in samples
                    if sample.get("x") is not None
                ),
                key=lambda item: item[0],
            )
            if (
                len(values) < 2
                or values[0][0] > 1e-6
                or values[-1][0] < bar_length - 1e-6
            ):
                return 1.0
            for position, sample in values:
                raw_y = float(sample.get("moment_y", 0.0))
                raw_z = float(sample.get("moment_z", 0.0))
                if not isfinite(position) or not isfinite(raw_y) or not isfinite(raw_z):
                    return 1.0
                moment_y = raw_y * (
                    1 if cap.family in {"L Formado", "Cartola Formado"} else -1
                )
                moment_z = -raw_z
                component = float((cap.axis_transform.T @ np.array([moment_y, moment_z]))[axis])
                station = start + position * (end - start) / bar_length
                curve.append((station, abs(component)))
            coverage.append((left, right))

        if not curve or not coverage:
            return 1.0
        coverage.sort()
        covered_to = lo
        for left, right in coverage:
            if right <= lo or left >= hi:
                continue
            if left > covered_to + 1e-6:
                return 1.0
            covered_to = max(covered_to, right)
        if covered_to < hi - 1e-6:
            return 1.0

        # Adjacent members share a station. Keep the largest absolute value at
        # a duplicate station so that a discontinuity is treated safely.
        by_station = {}
        for station, moment in curve:
            by_station[station] = max(moment, by_station.get(station, 0.0))
        diagram = sorted(by_station.items())
        if diagram[0][0] > lo + 1e-6 or diagram[-1][0] < hi - 1e-6:
            return 1.0

        def interpolate(position):
            for (x0, m0), (x1, m1) in pairwise(diagram):
                if x0 - 1e-9 <= position <= x1 + 1e-9:
                    if x1 <= x0 + 1e-12:
                        return max(m0, m1)
                    ratio = min(1.0, max(0.0, (position - x0) / (x1 - x0)))
                    return m0 + (m1 - m0) * ratio
            return None

        samples_in_interval = [
            moment for station, moment in diagram if lo < station < hi
        ]
        boundary_moments = (interpolate(lo), interpolate(hi))
        if any(moment is None for moment in boundary_moments):
            return 1.0
        maximum = max((*samples_in_interval, *boundary_moments))
        if maximum <= 1e-12:
            return 1.0
        quarter_moments = tuple(
            interpolate(lo + (hi - lo) * fraction)
            for fraction in (0.25, 0.5, 0.75)
        )
        if any(moment is None or not isfinite(moment) for moment in quarter_moments):
            return 1.0
        ma, mb, mc = quarter_moments
        factor = 12.5 * maximum / (2.5 * maximum + 3.0 * ma + 4.0 * mb + 3.0 * mc)
        # NBR 14762:2010, 9.8.2.2 bounds the calculated factor to 3.0.
        return min(3.0, max(1.0, factor)) if isfinite(factor) else 1.0
    except (KeyError, TypeError, ValueError, ZeroDivisionError, ArithmeticError, np.linalg.LinAlgError):
        return 1.0


class Capacities:
    def __init__(
        self, family, dims, mirrored, material, lengths, cb=1.0, spacing=0.0, net_area=None, panel=None, *,
        method="MRD", distortional_length_mm=None, rotational_spring_n=0.0,
        cb_y=None, cb_z=None, cm_y=1.0, cm_z=1.0,
    ):
        if method not in METHODS:
            raise ValueError("Método de verificação inválido.")
        self.method = method
        self.geometry = dict(dims)
        self.lip = self.geometry.get("c", 0.0) if family in LIPPED else 0.0
        self._moments = {}
        self._flexion = {}
        self.family = family
        self.sec = sec = section(family, dims, mirrored)
        self.axis_transform = sec.principal_transform
        self.notes = []
        if distortional_length_mm is not None and (
            not isfinite(distortional_length_mm) or distortional_length_mm <= 0
        ):
            raise ValueError("O comprimento entre contenções distorcionais deve ser positivo.")
        if not isfinite(rotational_spring_n) or rotational_spring_n < 0:
            raise ValueError("A rigidez rotacional distorcional deve ser não negativa.")
        self.distortional_length_mm = distortional_length_mm
        self.rotational_spring_n = rotational_spring_n
        if family not in LIPPED and (distortional_length_mm is not None or rotational_spring_n > 0):
            self.notes.append("Os parâmetros de contenção distorcional não se aplicam a esta seção.")
        if family == "L Formado" and abs(self.geometry["d"] - self.geometry["bf"]) <= 1e-8 * max(
            self.geometry["d"], self.geometry["bf"]
        ):
            self.notes.append("Cantoneira de abas iguais verificada nos eixos principais; momentos e cortantes foram transformados para essa base.")
        e, g, nu, _, fy, fu = material
        e, g, fy, fu = (v / 1000 for v in (e, g, fy, fu))
        if min(e, g, fy, fu) <= 0 or not 0 < nu < 0.5:
            raise ValueError("Propriedades elásticas ou resistências do aço inválidas.")
        self.tension = tension_resistance(sec.area, net_area or sec.area, fy, fu)
        self.fy = fy
        self.fu = fu
        self.net_area = net_area or sec.area
        self.elastic = e
        self.shear_modulus = g
        self.poisson = nu
        self.cb = cb
        self.cb_y = cb if cb_y is None else cb_y
        self.cb_z = cb if cb_z is None else cb_z
        if any(not isfinite(value) or value < 1.0 for value in (self.cb_y, self.cb_z)):
            raise ValueError("Os fatores Cb devem ser finitos e maiores ou iguais a 1,0.")
        self.cm_y = cm_y
        self.cm_z = cm_z
        if any(not isfinite(value) or value <= 0 for value in (self.cm_y, self.cm_z)):
            raise ValueError("Os fatores Cm devem ser finitos e maiores que zero.")
        self.panel = panel
        self.panel_factor = (
            None
            if panel is None
            else panel.factor(
                family,
                dict(dims),
                sec.flats[1][0],
                fy,
            )
        )
        self.nc_local, *self.mc = critical_loads(
            family, dims, e, nu, mirrored, distortional_length_mm
        )
        if rotational_spring_n > 0 and any(dist is not None for _local, dist in self.mc):
            self.notes.append(
                "A rigidez kφ foi aplicada à formulação analítica distorcional; modos obtidos apenas por faixas finitas não incluem essa mola."
            )
        ly, lz, lt, lb = (1000 * lengths[key] for key in ("Ly", "Lz", "Lt", "Lb"))
        # Axis vectors are in cross-section y/z coordinates; inertia equals
        # the second moment of the coordinate perpendicular to the axis.
        values, vectors = np.linalg.eigh(sec.inertia)
        # The eigenvector for the minimum coordinate inertia lies on the
        # major bending axis.
        major_axis = vectors[:, 0]
        # Transfer the directional K·L to the closest principal axis. For a
        # section at 45°, keep the longer unsupported length in both axes.
        alignment = abs(major_axis[0]) - abs(major_axis[1])
        if abs(alignment) < 1e-7:
            le_major = le_minor = max(ly, lz)
            minor_ltb = max(lb, lz)
        elif alignment > 0:
            le_major, le_minor, minor_ltb = ly, lz, lz
        else:
            le_major, le_minor, minor_ltb = lz, ly, lb
        radii = (sqrt(values[1] / sec.area), sqrt(values[0] / sec.area))
        self.slenderness = max(le_major / radii[0], le_minor / radii[1])
        self.slenderness_inputs = {
            "KL1_mm": float(le_major),
            "KL2_mm": float(le_minor),
            "r1_mm": radii[0],
            "r2_mm": radii[1],
        }
        n_major = _euler(e, values[1], le_major)
        n_minor = _euler(e, values[0], le_minor)
        self.r0 = r0 = sqrt(np.trace(sec.inertia) / sec.area + sec.shear_center @ sec.shear_center)
        # The section-properties panel calls this same polar radius rt.
        self.rt = r0
        n_torsion = (_euler(e, sec.warping, lt) + g * sec.torsion) / r0**2
        sx, sz = vectors.T @ sec.shear_center / r0
        metric = np.array([[1.0, 0.0, sx], [0.0, 1.0, sz], [sx, sz, 1.0]])
        inverse_sqrt = np.diag([1 / sqrt(n_major), 1 / sqrt(n_minor), 1 / sqrt(n_torsion)])
        ne = 1 / eigh(inverse_sqrt @ metric @ inverse_sqrt, eigvals_only=True)[-1] / 1000
        nominal = global_compression_resistance(sec.area, sec.area, fy, ne) * 1.2
        local, dist_fsm = self.nc_local
        compression_method, fallback = method, ""
        width_trace = {}
        local_source = "faixas finitas" if local is not None else None
        if method == "MSE":
            if local is None:
                stress = tabulated_local_stress(family, self.geometry, e, nu)
                if stress is not None:
                    local = stress * sec.area / 1000
                    local_source = "coeficiente tabulado"
        if method == "MLE":
            try:
                area, *_ = effective_properties(sec, e, nominal * 1000 / sec.area, 0.0, 1, self.lip, trace=width_trace)
                resistance = nominal * area / sec.area
            except WidthMethodLimit as error:
                compression_method, fallback = "MRD", str(error)
        compression_unavailable = ""
        if compression_method != "MLE" and local is None:
            resistance = None
            area = sec.area
            compression_unavailable = (
                f"Não foi encontrado esforço crítico local para aplicar o método {compression_method}."
            )
        elif compression_method != "MLE":
            resistance = _local(nominal, local)
            area = sec.area * resistance / nominal
        compression_dist_exempt = compression_method != "MRD" and distortional_exempt(family, self.geometry)
        dist_fcrd = None if compression_dist_exempt else distortional_critical_stress(
            family, self.geometry, sec.thickness, e, g, nu,
            restraint_length_mm=distortional_length_mm,
            rotational_spring_n=rotational_spring_n,
        )
        if compression_dist_exempt:
            dist = None
            dist_source = "dispensada pelos limites geométricos"
        elif dist_fsm is not None and rotational_spring_n <= 0:
            dist = dist_fsm
            dist_source = "faixas finitas"
        elif dist_fcrd is not None:
            dist = sec.area * dist_fcrd / 1000
            dist_source = "formulação analítica de instabilidade distorcional"
        else:
            dist = dist_fsm
            dist_source = "faixas finitas" if dist is not None else None
        if family == "Cartola Formado" and dist_fcrd is not None and (dist_fsm is None or rotational_spring_n > 0):
            self.notes.append(
                "A flambagem distorcional da cartola usa uma idealização de seção com mesa e enrijecedor; confirme o modo por análise elástica."
            )
        if rotational_spring_n > 0 and dist_fcrd is not None:
            self.notes.append("A rigidez kφ informada foi incluída na formulação analítica distorcional em compressão.")
        if dist is None and family in {"C Formado", "Z90 Formado", "Cartola Formado"} and not compression_dist_exempt:
            compression_unavailable = " ".join(part for part in (
                compression_unavailable,
                "A flambagem distorcional não foi identificada e não há resultado analítico aplicável.",
            ) if part)
        self.notes.extend(width_trace.get("warnings", ()))
        global_rd = resistance / 1.2 if resistance is not None else None
        dist_rd = distortional_compression_resistance(sec.area, fy, dist) if dist else None
        self.nc = None if resistance is None or compression_unavailable else min(
            global_rd, dist_rd if dist_rd is not None else inf
        )
        self.compression = {
            "method": compression_method,
            "fallback": fallback,
            "unavailable": compression_unavailable,
            "Aef_mm2": float(area) if compression_method != "MRD" else None,
            "width_trace": width_trace if compression_method == "MLE" else None,
            "N_local_kn": local if compression_method != "MLE" else None,
            "N_local_source": local_source if compression_method != "MLE" else None,
            "N_dist_kn": dist,
            "N_dist_source": dist_source,
            "N_dist_fsm_kn": dist_fsm,
            "Fcr_dist_mpa": dist_fcrd,
            "Ag_mm2": sec.area,
            "fy_mpa": fy,
            "N_Re_kn": float(nominal),
            "Nc_global_rd_kn": float(global_rd) if global_rd is not None else None,
            "Nc_dist_rd_kn": dist_rd,
        }
        self.ne = ne
        self.lengths = lengths
        self.ny = _euler(e, sec.inertia[1, 1], ly)
        self.nz = _euler(e, sec.inertia[0, 0], lz)
        self.ne_minor_ltb = _euler(e, values[0], minor_ltb)
        self.nt_ltb = (_euler(e, sec.warping, lb) + g * sec.torsion) / r0**2
        self.ny_ltb = _euler(e, sec.inertia[1, 1], lb)
        self.nz_ltb = _euler(e, sec.inertia[0, 0], lb)
        if family == "Z90 Formado":
            self.ne_minor_ltb = self.nz_ltb
        self.v = [0.0, 0.0]
        self.shear_plates = ([], [])
        self.stiffened = False
        if family == "L Formado":
            leg_plates = []
            for h, _direction, _free in sec.flats:
                rd = web_shear_resistance(h, sec.thickness, fy, e, 1.2)
                leg_plates.append({
                    "h_mm": float(h), "t_mm": sec.thickness, "kv": 1.2,
                    "fy_mpa": fy, "E_mpa": e, "V_Rd_kn": float(rd),
                })
            governing = min(leg_plates, key=lambda plate: plate["V_Rd_kn"])
            self.v = [governing["V_Rd_kn"], governing["V_Rd_kn"]]
            self.shear_plates = ([governing.copy()], [governing.copy()])
        for h, direction, free in (() if family == "L Formado" else sec.flats):
            axis = 0 if abs(direction[0]) > 0.9 else 1
            kv = 5.0
            if free:
                if family in {"U Formado", "L Formado"}:
                    kv = 1.2
                elif family == "Z Formado":
                    kv = 5.0
                else:
                    continue
            if axis == 1 and not free and 0 < spacing / h <= min(3.0, (260 * sec.thickness / h) ** 2):
                kv += 5 / (spacing / h) ** 2
                self.stiffened = True
            rd = web_shear_resistance(h, sec.thickness, fy, e, kv)
            self.v[axis] += rd
            self.shear_plates[axis].append(
                {
                    "h_mm": float(h),
                    "t_mm": sec.thickness,
                    "kv": float(kv),
                    "fy_mpa": fy,
                    "E_mpa": e,
                    "V_Rd_kn": float(rd),
                }
            )

    def flexion_parameters(self, axis, sign):
        self.moment(axis, sign)
        return self._flexion[axis, sign]

    def moment(self, axis, sign):
        key = axis, sign
        if key not in self._moments:
            self._moments[key] = self._calculate_moment(axis, sign)
        return self._moments[key]

    def _calculate_moment(self, axis, sign):
        sec = self.sec
        coordinate = 1 - axis
        fibres = sign * sec.fibres[:, coordinate]
        inertia = sec.inertia[coordinate, coordinate]
        my = self.fy * inertia / max(abs(fibres)) / 1e6
        mc = self.fy * inertia / max(fibres) / 1e6
        local, dist_fsm = self.mc[2 * axis + (sign < 0)]
        dist = dist_fsm
        me = self._critical_moment(axis, sign)
        method, fallback = self.method, ""
        local_source = "faixas finitas" if local is not None else None
        width_yield, width_ltb = {}, {}
        distortional_source = "faixas finitas" if dist is not None else None
        distortional_fcrd = None
        analytical_distortion_applies = (
            axis == 0
            and (
                self.family in {"C Formado", "Z90 Formado"}
                or (self.family == "Cartola Formado" and sign < 0)
            )
        )
        if axis == 0 and self.family == "Cartola Formado" and sign > 0:
            dist = None
            distortional_source = "dispensada: mesas tracionadas"
        if analytical_distortion_applies and (dist is None or self.rotational_spring_n > 0):
            distortional_fcrd = distortional_critical_stress(
                self.family, self.geometry, sec.thickness, self.elastic, self.shear_modulus,
                self.poisson, bending=True,
                restraint_length_mm=self.distortional_length_mm,
                rotational_spring_n=self.rotational_spring_n,
            )
            if distortional_fcrd is not None:
                dist = distortional_fcrd * inertia / max(fibres) / 1e6
                distortional_source = "formulação analítica de instabilidade distorcional"
                if self.rotational_spring_n > 0:
                    self.notes.append("A rigidez kφ informada foi incluída na formulação analítica distorcional em flexão.")
                if self.family == "Cartola Formado":
                    self.notes.append(
                        "A flambagem distorcional da cartola usa uma idealização de seção com mesa e enrijecedor; confirme o modo por análise elástica."
                    )
        chi = _bending_global(sqrt(mc / me)) if me else 1.0
        unavailable = ""
        if method == "MLE":
            try:
                w_yield = effective_modulus(
                    sec, self.elastic, coordinate, sign, self.fy, False, self.lip, trace=width_yield
                )
                w_ltb = effective_modulus(
                    sec, self.elastic, coordinate, sign, chi * self.fy, True, self.lip, trace=width_ltb
                )
                rd_local = w_yield * self.fy / 1.1e6
                rd_ltb = w_ltb * chi * self.fy / 1.1e6
                rd = min(rd_local, rd_ltb)
            except WidthMethodLimit as error:
                method, fallback = "MRD", str(error)
                local_source = "faixas finitas" if local is not None else None
        if method == "MSE":
            if local is None and axis == 0:
                stress = tabulated_local_stress(
                    self.family, self.geometry, self.elastic, self.poisson, True
                )
                if stress is not None:
                    local = stress * mc / self.fy
                    local_source = "coeficiente tabulado"
            if local is None:
                unavailable = f"Não foi encontrado momento crítico local para aplicar o método MSE neste eixo."
                rd_local = rd_ltb = rd = None
            else:
                rd_local = my / 1.1 * section_factor(sqrt(my / local))
                rd_ltb = chi * mc / 1.1 * section_factor(sqrt(chi * mc / local))
                rd = min(rd_local, rd_ltb)
        elif method == "MRD":
            if local is None and axis == 0:
                stress = tabulated_local_stress(
                    self.family, self.geometry, self.elastic, self.poisson, True
                )
                if stress is not None:
                    local = stress * mc / self.fy
                    local_source = "coeficiente tabulado"
            if local is None:
                unavailable = "Não foi encontrado momento crítico local para aplicar o método MRD neste eixo."
                rd_local = rd_ltb = rd = None
            else:
                nominal = my * _bending_global(sqrt(my / me)) if me else my
                rd_local = _local(my, local) / 1.1
                rd = rd_ltb = _local(nominal, local) / 1.1
        panel_rd = None
        if self.panel_applies(axis, sign) and rd_local is not None:
            rd = panel_rd = self.panel_factor * rd_local
        if axis == 0 and method != "MRD" and distortional_exempt(self.family, self.geometry, True):
            dist = None
            distortional_source = "dispensada pelos limites geométricos"
        distortion_required = (
            axis == 0 and self.family in {"C Formado", "Z90 Formado"}
        ) or (axis == 0 and self.family == "Cartola Formado" and sign < 0) or (
            axis == 1 and self.family in {"C Formado", "Z90 Formado", "Cartola Formado"}
        )
        if (
            dist is None
            and distortion_required
            and not (axis == 0 and method != "MRD" and distortional_exempt(self.family, self.geometry, True))
        ):
            distortional_unavailable = "A flambagem distorcional não foi identificada neste eixo e não há resultado analítico aplicável."
            unavailable = " ".join(part for part in (unavailable, distortional_unavailable) if part)
        dist_rd = float(my * section_factor(sqrt(my / dist)) / 1.1) if dist else None
        if dist_rd is not None and rd is not None:
            rd = min(rd, dist_rd)
        cb_factor_name = "Cb,y" if axis == 0 else "Cb,z"
        cb_factor_value = float(self.cb_y if axis == 0 else self.cb_z)
        cm_factor_name = "Cm,y" if axis == 0 else "Cm,z"
        cm_factor_value = float(self.cm_y if axis == 0 else self.cm_z)
        cb_formula_kind = self._cb_formula_kind(axis)
        me_substitution = {}
        if me is not None and isfinite(me) and cb_formula_kind in {"direct", "half_minor"}:
            me_substitution = {"r0_mm": self.r0, "rt_mm": self.rt, "nt_n": self.nt_ltb}
            if cb_formula_kind == "half_minor":
                me_substitution["n_minor_n"] = self.ne_minor_ltb
            else:
                me_substitution["n_perp_n"] = self.nz_ltb if axis == 0 else self.ny_ltb
            if all(isfinite(value) for value in me_substitution.values()):
                me_substitution = {key: float(value) for key, value in me_substitution.items()}
            else:
                me_substitution = {}
        if method == "MLE":
            self.notes.extend(width_yield.get("warnings", ()))
            self.notes.extend(width_ltb.get("warnings", ()))
        self._flexion[axis, sign] = {
            "method": method,
            "fallback": fallback,
            "unavailable": unavailable,
            "Wef_mm3": float(rd_local * 1.1e6 / self.fy) if method != "MRD" and rd_local is not None else None,
            "M_local_kn_m": local if method != "MLE" else None,
            "M_local_source": local_source,
            "M_dist_kn_m": dist,
            "M_dist_source": distortional_source,
            "Fcr_dist_mpa": distortional_fcrd,
            "Me_kn_m": float(me) if me is not None and isfinite(me) else None,
            "fator_R": self.panel_factor if panel_rd is not None else None,
            "fy_mpa": self.fy,
            "M_yield_kn_m": float(my),
            "M_comp_kn_m": float(mc),
            "Cb": cb_factor_value,
            cb_factor_name: cb_factor_value,
            "Cb_formula_kind": cb_formula_kind,
            "Me_substitution": me_substitution,
            "Cm": cm_factor_value,
            cm_factor_name: cm_factor_value,
            "Wg_mm3": float(my * 1e6 / self.fy),
            "chi_flt": float(_bending_global(sqrt(my / me)) if me and method == "MRD" else chi),
            "M_local_rd_kn_m": float(rd_local) if rd_local is not None else None,
            "M_stability_rd_kn_m": float(rd_ltb) if rd_ltb is not None else None,
            "M_panel_rd_kn_m": float(panel_rd) if panel_rd is not None else None,
            "M_dist_rd_kn_m": dist_rd,
            "Wcef_mm3": float(w_ltb) if method == "MLE" else None,
            "width_yield": width_yield if method == "MLE" else None,
            "width_ltb": width_ltb if method == "MLE" else None,
        }
        return rd, rd_local, me

    def panel_applies(self, axis, sign):
        return axis == 0 and self.panel_factor is not None and self.panel.flange * sign < 0

    def _cb_formula_kind(self, axis):
        """Identify whether Cb enters the implemented elastic critical moment."""
        if self.family.startswith("Z"):
            return "half_minor" if axis == 0 else None
        if self.family == "L Formado" and abs(self.geometry["d"] - self.geometry["bf"]) > (
            1e-8 * max(self.geometry["d"], self.geometry["bf"])
        ):
            return None
        symmetry_axis = int(self.family == "Cartola Formado")
        return "direct" if axis == symmetry_axis else None

    def _critical_moment(self, axis, sign):
        cb = self.cb_y if axis == 0 else self.cb_z
        if self.family == "L Formado" and abs(self.geometry["d"] - self.geometry["bf"]) > 1e-8 * max(
            self.geometry["d"], self.geometry["bf"]
        ):
            return None
        if self.family.startswith("Z"):
            if axis:
                return inf if self.sec.inertia[1, 1] > self.sec.inertia[0, 0] else None
            return 0.5 * cb * self.rt * sqrt(self.ne_minor_ltb * self.nt_ltb) / 1e6
        symmetry_axis = int(self.family == "Cartola Formado")
        if axis == symmetry_axis:
            perpendicular = self.nz_ltb if axis == 0 else self.ny_ltb
            radius = self.rt if axis == 0 else self.r0
            return cb * radius * sqrt(perpendicular * self.nt_ltb) / 1e6
        ns = self.ny_ltb if symmetry_axis == 0 else self.nz_ltb
        coordinate = 1 - axis
        s = self.sec
        offset = s.shear_center[coordinate]
        x = s.samples[:, coordinate]
        # Annex E uses the coordinate directed away from the shear centre.
        j = -np.sign(offset) * (s.weights @ (x * np.sum(s.samples**2, axis=1))) / (
            2 * s.inertia[coordinate, coordinate]
        ) + abs(offset)
        cs = 1 if sign * offset > 0 else -1
        radius = self.rt if axis == 0 else self.r0
        root = sqrt(j * j + radius**2 * self.nt_ltb / ns)
        cm = self.cm_y if axis == 0 else self.cm_z
        return radius**2 * self.nt_ltb / (root - cs * j) / cm / 1e6

    def width_check(self, n, my):
        ratios = []
        for i, (width, direction, free) in enumerate(self.sec.flats):
            adjacent_to_lip = self.family in {"C Formado", "Z90 Formado", "Cartola Formado"} and (
                i in (1, len(self.sec.flats) - 2)
            )
            limit = 60 if free or adjacent_to_lip else 500
            if self.family in {"U Formado", "Z Formado"} and not free:
                limit = 90 if self.family == "U Formado" and n > 0.001 else inf
            if not free and abs(direction[1]) > 0.9 and abs(my) > 0.001:
                limit = min(limit, 300 if self.stiffened else 200)
            if isfinite(limit):
                ratios.append((float(width / self.sec.thickness / limit), float(width), float(limit)))
        return max(ratios, default=(0.0, None, None))

    def width_ratio(self, n, my):
        return self.width_check(n, my)[0]


def _check(key, demand, resistance=None, detail="", **parameters):
    title, clause, rd_key = RULES[key]
    method = parameters.get("method")
    if method in {"MLE", "MSE"}:
        clause = "9.7.2 / 9.7.3" if key == "axial_compression" else "9.8.2"
    utilization = float(demand / resistance) if resistance and demand is not None else None
    if utilization is not None and utilization > 1:
        status = "checked"
    elif detail or (demand is not None and demand > 0.001 and utilization is None):
        status = "not_checked"
    elif demand is None or demand <= 0.001:
        status = "not_applicable"
    else:
        status = "checked"
    demand = float(demand) if demand is not None else None
    resistance = float(resistance) if resistance is not None else None
    if rd_key:
        parameters[rd_key] = resistance * 100 if key.startswith("flexion") and resistance is not None else resistance
    demand_name = "applied_kn_cm" if key.startswith("flexion") else "applied_kn"
    return {
        "status": status,
        "utilization": utilization,
        "critical_check": title,
        "detail": detail,
        "clause": clause,
        "parameters": parameters,
        demand_name: demand * 100 if key.startswith("flexion") else demand,
    }


def sample_checks(cap, sample):
    n, my, mz, vy, vz = (float(sample.get(k, 0.0)) for k in ("axial", "moment_y", "moment_z", "shear_y", "shear_z"))
    if not all(isfinite(v) for v in (n, my, mz, vy, vz)):
        raise ValueError("Esforços de cálculo não finitos.")
    my, mz = cap.axis_transform.T @ np.array([my, mz])
    vy, vz = cap.axis_transform.T @ np.array([vy, vz])
    fy, fy_local, me_y = cap.moment(0, 1 if my >= 0 else -1)
    fz, fz_local, me_z = cap.moment(1, 1 if mz >= 0 else -1)
    fy_data = cap.flexion_parameters(0, 1 if my >= 0 else -1)
    fz_data = cap.flexion_parameters(1, 1 if mz >= 0 else -1)
    t = cap.tension
    nt = t.resistance_kn
    missing_ltb = "A flambagem lateral com torção requer verificação específica neste eixo."
    error_y = " ".join(part for part in (
        fy_data.get("unavailable", ""), missing_ltb if abs(my) > 0.001 and me_y is None else ""
    ) if part)
    error_z = " ".join(part for part in (
        fz_data.get("unavailable", ""), missing_ltb if abs(mz) > 0.001 and me_z is None else ""
    ) if part)
    bend = (abs(my) / fy + abs(mz) / fz) if fy and fz else None
    ratios = {
        "My_sd": abs(my), "Mz_sd": abs(mz),
        "My_rd": float(fy) if fy is not None else None,
        "Mz_rd": float(fz) if fz is not None else None,
    }
    interaction = []
    interaction_unavailable = False
    for axis, moment, local_rd, force, shear, stiffened in (
        ("y", abs(my), fy_local, abs(vz), cap.v[1], cap.stiffened),
        ("z", abs(mz), fz_local, abs(vy), cap.v[0], False),
    ):
        if shear:
            if moment > 0.001 and local_rd is None:
                interaction_unavailable = True
                interaction.append({
                    "axis": axis, "M_sd": moment, "M_rd": None, "V_sd": force,
                    "V_rd": float(shear), "stiffened": stiffened, "applies": True,
                    "ratio": None,
                })
                continue
            m_ratio, v_ratio = (moment / local_rd if moment > 0.001 else 0.0), force / shear
            applies = not stiffened or (m_ratio > 0.5 and v_ratio > 0.7)
            value = ((0.6 * m_ratio + v_ratio) / 1.3 if stiffened else m_ratio**2 + v_ratio**2) if applies else 0.0
            interaction.append(
                {
                    "axis": axis,
                    "M_sd": moment,
                    "M_rd": float(local_rd) if local_rd is not None else None,
                    "V_sd": force,
                    "V_rd": float(shear),
                    "stiffened": stiffened,
                    "applies": bool(applies),
                    "ratio": float(value),
                }
            )
    bt_ratio, width, bt_limit = cap.width_check(n, my)
    flexion_oblique_demand = bend if bend is not None and abs(my) > 0.001 and abs(mz) > 0.001 else 0.0
    flexion_oblique_detail = "" if bend is not None else (error_y or error_z)
    flexion_tension_demand = (
        -n / nt + bend if n < -0.001 and bend is not None and bend > 0.001
        else None if n < -0.001 and bend is None and (abs(my) > 0.001 or abs(mz) > 0.001)
        else 0.0
    )
    flexion_compression_demand = (
        n / cap.nc + bend if n > 0.001 and cap.nc and bend is not None and bend > 0.001
        else None if n > 0.001 and bend is None and (abs(my) > 0.001 or abs(mz) > 0.001)
        else None if n > 0.001 and cap.nc is None and (bend is not None and bend > 0.001)
        else 0.0
    )
    flexion_compression_detail = " ".join(part for part in (
        "Resistência à compressão indisponível para a interação." if n > 0.001 and cap.nc is None and bend and bend > 0.001 else "",
        cap.compression.get("unavailable", "") if n > 0.001 and bend and bend > 0.001 else "",
        error_y if abs(my) > 0.001 else "", error_z if abs(mz) > 0.001 else "",
    ) if part)
    flexion_tension_detail = " ".join(part for part in (
        flexion_oblique_detail if flexion_tension_demand is None else "",
        error_y if n < -0.001 and abs(my) > 0.001 else "",
        error_z if n < -0.001 and abs(mz) > 0.001 else "",
    ) if part)
    return {
        "axial_tension": _check(
            "axial_tension",
            max(-n, 0),
            nt,
            Ag_mm2=cap.sec.area,
            An0_mm2=cap.net_area,
            fy_mpa=cap.fy,
            fu_mpa=cap.fu,
            Nt_escoamento_kn=t.gross_yield_kn,
            Nt_ruptura_kn=t.net_fracture_kn,
        ),
        "axial_compression": _check(
            "axial_compression", max(n, 0), cap.nc,
            cap.compression.get("unavailable", "") if n > 0.001 else "",
            Ne_kn=cap.ne, **cap.compression,
        ),
        "flexion_y": _check(
            "flexion_y",
            abs(my),
            fy,
            error_y,
            **cap.flexion_parameters(0, 1 if my >= 0 else -1),
        ),
        "flexion_z": _check(
            "flexion_z",
            abs(mz),
            fz,
            error_z,
            **cap.flexion_parameters(1, 1 if mz >= 0 else -1),
        ),
        "shear_y": _check(
            "shear_y",
            abs(vy),
            cap.v[0] or None,
            "" if cap.v[0] else "Sem alma aplicável em y.",
            plates=cap.shear_plates[0],
        ),
        "shear_z": _check(
            "shear_z",
            abs(vz),
            cap.v[1] or None,
            "" if cap.v[1] else "Sem alma aplicável em z.",
            plates=cap.shear_plates[1],
        ),
        "flexao_obliqua": _check(
            "flexao_obliqua", flexion_oblique_demand, 1.0, flexion_oblique_detail, **ratios
        ),
        "flexotracao": _check(
            "flexotracao",
            flexion_tension_demand,
            1.0,
            flexion_tension_detail,
            N_sd=max(-n, 0),
            N_rd=nt,
            **ratios,
        ),
        "flexocompressao": _check(
            "flexocompressao",
            flexion_compression_demand,
            1.0,
            flexion_compression_detail,
            N_sd=max(n, 0),
            N_rd=cap.nc,
            **ratios,
        ),
        "moment_shear": _check(
            "moment_shear",
            None if interaction_unavailable else max((row["ratio"] for row in interaction), default=0.0),
            1.0,
            "Momento resistente local indisponível para a interação momento-cortante." if interaction_unavailable else "",
            pairs=interaction,
        ),
        "width_thickness": _check(
            "width_thickness", bt_ratio, 1.0, b_mm=width, t_mm=cap.sec.thickness, bt_limit=bt_limit
        ),
        "slenderness": _check(
            "slenderness",
            cap.slenderness if n > 0.001 else 0.0,
            200.0,
            lambda_compression_max=cap.slenderness,
            tension_limit=300.0,
            compression_limit=200.0,
            **cap.slenderness_inputs,
        ),
    }


def verify_formed(element, model, method="MRD"):
    checks = {}
    try:
        members = [model.bars[name] for name in element.member_names]
        m = members[0]
        if any(
            (other.section, other.geometry_dict(), other.material, other.section_mirrored)
            != (m.section, m.geometry_dict(), m.material, m.section_mirrored)
            for other in members
        ):
            raise ValueError("O grupo contém diferentes seções, orientações ou materiais.")
        results = model.analysis_results
        if getattr(model, "_analysis_results_outdated", False):
            raise ValueError("A análise está desatualizada. Recalcule o modelo.")
        if not results or any(result.model_revision != model.revision for result in results):
            raise ValueError("Resultados de análise atuais indisponíveis.")
        if any(not r.member_results.get(name, {}).get("samples") for r in results for name in element.member_names):
            raise ValueError("Resultados de análise indisponíveis para todas as barras do elemento.")
        material = model.materials.get(m.material, ())
        if len(material) < 6:
            raise ValueError("Material sem propriedades de resistência.")
        restraints = restraint_lengths(model, element, results, {})
        lengths = restraints.lengths_m
        geometry = m.geometry_dict()
        radius = calculation_property(model, element, "ri_formed", None)
        if radius is not None:
            geometry["ri"] = radius
        dims = tuple(sorted(geometry.items()))
        panel_flange = calculation_property(model, element, "F_mesa", None)
        panel = (
            None
            if panel_flange is None
            else PanelRestraint(
                int(panel_flange),
                calculation_property(model, element, "F_vao", 0.0),
                calculation_property(model, element, "F_relacao", 0.0),
            )
        )
        distortional_length_mm = calculation_property(model, element, "Lm", None)
        rotational_spring_n = calculation_property(model, element, "kphi", 0.0) * 1000.0
        cb_override = calculation_property(model, element, "Cb", None)
        cb_y_override = calculation_property(model, element, "Cby", None)
        cb_z_override = calculation_property(model, element, "Cbz", None)
        cb = cb_override if cb_override is not None else 1.0
        cap = Capacities(
            m.section,
            dims,
            m.section_mirrored,
            material,
            lengths,
            cb,
            calculation_property(model, element, "a_web", 0.0) * 1000,
            calculation_property(model, element, "An0", None),
            panel,
            method=method,
            distortional_length_mm=(1000.0 * distortional_length_mm) if distortional_length_mm else None,
            rotational_spring_n=rotational_spring_n,
            cb_y=cb_y_override if cb_y_override is not None else cb,
            cb_z=cb_z_override if cb_z_override is not None else cb,
            cm_y=calculation_property(model, element, "Cmy", 1.0),
            cm_z=calculation_property(model, element, "Cmz", 1.0),
        )
        for result in results:
            cap.cb_y = (
                cb_y_override
                if cb_y_override is not None
                else cb_override
                if cb_override is not None
                else _formed_cb_from_diagram(model, element, result, restraints, cap, 0)
            )
            cap.cb_z = (
                cb_z_override
                if cb_z_override is not None
                else cb_override
                if cb_override is not None
                else _formed_cb_from_diagram(model, element, result, restraints, cap, 1)
            )
            # The elastic critical moments are cached by axis/sign. Refresh
            # them because automatic Cb can differ between load combinations.
            cap._moments.clear()
            cap._flexion.clear()
            for name in element.member_names:
                for sample in result.member_results[name]["samples"]:
                    # Translate the solver diagram convention to compression-positive
                    # bending in the section axes used to build elastic stresses.
                    demand = {
                        **sample,
                        "moment_y": float(sample.get("moment_y", 0.0))
                        * (1 if m.section in {"L Formado", "Cartola Formado"} else -1),
                        "moment_z": -float(sample.get("moment_z", 0.0)),
                    }
                    for key, item in sample_checks(cap, demand).items():
                        if check_priority(item) >= check_priority(checks.get(key, {})):
                            checks[key] = {
                                **item,
                                "critical_member": name,
                                "critical_combination": result.load_reference,
                                "position_m": float(sample.get("x", 0.0)),
                            }
    except (ValueError, ArithmeticError, KeyError, np.linalg.LinAlgError, ArpackNoConvergence) as error:
        return {"status": "not_checked", "detail": str(error), "checks": {}, "standard": "NBR 14762:2010"}
    governing_checks = [
        item for key, item in checks.items() if key not in SUPPLEMENTAL_CHECKS
    ]
    governing = max(governing_checks, key=lambda item: item.get("utilization") or 0.0)
    rejected = [item for item in governing_checks if check_priority(item)[0] == 3]
    pending = [item for item in governing_checks if item["status"] == "not_checked"]
    summary = dict(max(rejected, key=check_priority) if rejected else governing)
    if pending and not rejected:
        details = tuple(dict.fromkeys(item["detail"] for item in pending if item["detail"]))
        summary.update(status="not_checked", detail=" ".join(details))
    elif governing_checks and all(item["status"] == "not_applicable" for item in governing_checks):
        summary.update(
            status="checked",
            utilization=0.0,
            detail="Nenhuma solicitação nas combinações analisadas; utilização considerada nula.",
        )
    return {
        **summary,
        "checks": checks,
        "standard": "NBR 14762:2010",
        "method": method,
        "lengths_m": lengths,
        "notes": list(dict.fromkeys([
            *( ["Anexo F fora do campo de aplicação. Flexão verificada sem contribuição do painel."]
               if cap.panel is not None and cap.panel_factor is None else [] ),
            *cap.notes,
        ])),
    }


def check_priority(item):
    utilization = item.get("utilization") or 0.0
    status = item.get("status")
    return (
        3
        if utilization > 1 and status == "checked"
        else 2
        if status == "not_checked"
        else 1
        if status == "checked"
        else 0,
        utilization,
    )
