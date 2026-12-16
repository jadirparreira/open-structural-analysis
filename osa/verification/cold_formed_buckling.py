"""Elastic buckling of open thin-walled sections using sinusoidal finite strips."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from math import ceil, isfinite, pi

import numpy as np
from scipy.linalg import cholesky_banded
from scipy.linalg.lapack import dtbtrs
from scipy.optimize import minimize_scalar
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import ArpackNoConvergence, LinearOperator, eigsh

FAMILIES = frozenset({"U Formado", "C Formado", "Z Formado", "Z90 Formado", "L Formado", "Cartola Formado"})
LIPPED = frozenset({"C Formado", "Z90 Formado", "Cartola Formado"})


@dataclass
class Section:
    points: np.ndarray
    flats: tuple
    folds: tuple
    thickness: float
    area: float
    inertia: np.ndarray
    shear_center: np.ndarray
    warping: float
    torsion: float
    fibres: np.ndarray
    samples: np.ndarray
    weights: np.ndarray
    principal_transform: np.ndarray
    centerline_centroid: np.ndarray


@lru_cache(maxsize=128)
def section(family, dimensions, mirrored=False):
    g = dict(dimensions)
    h, b, t = (g[name] for name in ("d", "bf", "t"))
    c = g.get("c", 0.0)
    r = g.get("ri", t)
    if not np.all(np.isfinite([h, b, t, c, r])) or min(h, b, t) <= 0 or r < 0 or (family in LIPPED and c <= 0):
        raise ValueError("Dimensões ou raio interno inválidos.")
    depth = (h - t) / 2
    width = b - t / 2
    if family == "L Formado":
        corners = [(0, h - t / 2), (0, 0), (width, 0)]
    elif family == "Cartola Formado":
        half = (b - t) / 2
        edge = half + c - t / 2
        corners = [(-edge, -depth), (-half, -depth), (-half, depth), (half, depth), (half, -depth), (edge, -depth)]
    else:
        sign = -1 if family.startswith("Z") else 1
        if family in LIPPED:
            width = b - t
        corners = [(width, depth), (0, depth), (0, -depth), (sign * width, -depth)]
        if family in LIPPED:
            corners = [(width, depth - c + t / 2), *corners, (sign * width, -depth + c - t / 2)]
    corners = np.asarray(corners, dtype=float)
    if mirrored:
        corners[:, 0] *= -1
    radius = r + t / 2
    points = [corners[0]]
    flats, folds = [], []
    for i, (start, end) in enumerate(pairwise(corners)):
        length = np.linalg.norm(end - start)
        trim_left = radius if i else 0.0
        trim_right = radius if i < len(corners) - 2 else 0.0
        flat = length - trim_left - trim_right
        if flat <= 0:
            raise ValueError("As partes planas não comportam o raio de dobra.")
        direction = (end - start) / length
        flat_end = end - trim_right * direction
        flats.append((flat, tuple(direction), i in (0, len(corners) - 2)))
        subdivisions = max(5, min(14, ceil(flat / 12)))
        points.extend(np.linspace(points[-1], flat_end, subdivisions + 1)[1:])
        if trim_right:
            next_dir = corners[i + 2] - end
            next_dir /= np.linalg.norm(next_dir)
            centre = flat_end + radius * next_dir
            first = len(points) - 1
            for angle in np.linspace(0, pi / 2, 5)[1:]:
                points.append(centre + radius * (np.sin(angle) * direction - np.cos(angle) * next_dir))
            folds.append((first, len(points) - 1))
    points = np.asarray(points)
    side = np.diff(points, axis=0)
    lengths = np.linalg.norm(side, axis=1)
    x, w = np.polynomial.legendre.leggauss(4)
    s = (x + 1) / 2
    weights = (lengths[:, None] * t * w / 2).ravel()
    samples = (points[:-1, None, :] + side[:, None, :] * s[None, :, None]).reshape(-1, 2)
    area = float(weights.sum())
    center = weights @ samples / area
    points -= center
    samples -= center
    inertia = (samples.T * weights) @ samples
    sector = np.r_[0.0, np.cumsum(points[:-1, 0] * side[:, 1] - points[:-1, 1] * side[:, 0])]
    omega = (sector[:-1, None] + np.diff(sector)[:, None] * s).ravel()
    omega -= weights @ omega / area
    linear = np.linalg.solve(inertia, (samples.T * weights) @ omega)
    shear_center = np.array([linear[1], -linear[0]])
    warping = float(weights @ (omega - samples @ linear) ** 2)
    normal = np.column_stack((-side[:, 1], side[:, 0])) / lengths[:, None]
    fibres = np.concatenate(
        [
            points[:-1] + t / 2 * normal,
            points[:-1] - t / 2 * normal,
            points[1:] + t / 2 * normal,
            points[1:] - t / 2 * normal,
        ]
    )
    result = Section(
        points,
        tuple(flats),
        tuple(folds),
        t,
        area,
        inertia,
        shear_center,
        warping,
        float(lengths.sum() * t**3 / 3),
        fibres,
        samples,
        weights,
        np.eye(2),
        center.copy(),
    )
    # The equal-leg angle is singly symmetric. Use its principal basis for the
    # section checks and the finite-strip load cases; the caller transforms
    # applied moments into this basis before checking them.
    if family == "L Formado" and abs(h - b) <= 1e-8 * max(h, b):
        _eigenvalues, axes = np.linalg.eigh(result.inertia)
        if (axes.T @ result.shear_center)[0] > 0:
            axes[:, 0] *= -1
            axes[:, 1] *= -1
        result.points = result.points @ axes
        result.fibres = result.fibres @ axes
        result.samples = result.samples @ axes
        result.inertia = axes.T @ result.inertia @ axes
        result.shear_center = axes.T @ result.shear_center
        result.flats = tuple((width, tuple(np.asarray(direction) @ axes), free) for width, direction, free in result.flats)
        result.principal_transform = axes
    return result


class StripModel:
    def __init__(self, sec, e, nu):
        self.sec = sec
        self.ndof = len(sec.points) * 4
        self.elastic = [np.zeros((self.ndof, self.ndof)) for _ in range(5)]
        self.geometric = []
        t = sec.thickness
        q = e / (1 - nu**2) * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
        x, w = np.polynomial.legendre.leggauss(4)
        for i, vector in enumerate(np.diff(sec.points, axis=0)):
            b = np.linalg.norm(vector)
            dx, dy = vector / b
            transform = np.kron(np.eye(2), np.array([[1, 0, 0, 0], [0, dx, dy, 0], [0, -dy, dx, 0], [0, 0, 0, 1]]))
            ix = slice(4 * i, 4 * i + 8)
            geo = []
            for s, weight in zip((x + 1) / 2, w * b / 2):
                u = np.zeros(8)
                u[[0, 4]] = 1 - s, s
                v = np.zeros(8)
                v[[1, 5]] = 1 - s, s
                du = np.zeros(8)
                du[[0, 4]] = -1 / b, 1 / b
                dv = np.zeros(8)
                dv[[1, 5]] = -1 / b, 1 / b
                f = np.zeros(8)
                df = f.copy()
                ddf = f.copy()
                f[[2, 3, 6, 7]] = (
                    1 - 3 * s * s + 2 * s**3,
                    b * (s - 2 * s * s + s**3),
                    3 * s * s - 2 * s**3,
                    b * (-s * s + s**3),
                )
                df[[2, 3, 6, 7]] = (
                    (-6 * s + 6 * s * s) / b,
                    1 - 4 * s + 3 * s * s,
                    (6 * s - 6 * s * s) / b,
                    -2 * s + 3 * s * s,
                )
                ddf[[2, 3, 6, 7]] = (-6 + 12 * s) / b**2, (-4 + 6 * s) / b, (6 - 12 * s) / b**2, (-2 + 6 * s) / b
                membrane = (np.array([0 * u, dv, du]), np.array([-u, 0 * u, v]))
                bending = (
                    np.array([0 * f, -ddf, 0 * f]),
                    np.array([0 * f, 0 * f, -2 * df]),
                    np.array([f, 0 * f, 0 * f]),
                )
                # Longitudinal sine and cosine terms enter separate strain components.
                for basis, thickness in ((membrane, t), (bending, t**3 / 12)):
                    for p, left in enumerate(basis):
                        for j, right in enumerate(basis):
                            self.elastic[p + j][ix, ix] += (
                                weight * thickness * (transform.T @ left.T @ q @ right @ transform)
                            )
                geo.append(weight * t * transform.T @ (np.outer(v, v) + np.outer(f, f)) @ transform)
            self.geometric.append((ix, np.asarray(geo)))

    def curve(self, stress, mode_count=1):
        geometric = np.zeros_like(self.elastic[0])
        for (ix, matrices), sig in zip(self.geometric, stress.reshape(-1, 4)):
            geometric[ix, ix] += np.einsum("i,ijk->jk", sig, matrices)

        geometric = csr_matrix(geometric)
        bands = [[np.pad(np.diagonal(matrix, -i), (0, i)) for i in range(8)] for matrix in self.elastic]
        k0, k1, k2, k3, k4 = map(np.asarray, bands)
        start = np.random.default_rng(14762).normal(size=self.ndof)

        def at(length):
            wave = (pi / length) ** 2
            lower = cholesky_banded(
                k0 / wave + k1 / np.sqrt(wave) + k2 + k3 * np.sqrt(wave) + k4 * wave, lower=True, check_finite=False
            )

            def triangular(vector, transpose=b"N"):
                return dtbtrs(lower, vector.reshape(-1, 1), uplo=b"L", trans=transpose)[0][:, 0]

            def product(vector):
                return triangular(geometric @ triangular(vector, b"T"))

            operator = LinearOperator(geometric.shape, matvec=product, dtype=float)
            try:
                maximum, modes = eigsh(operator, k=mode_count, which="LA", v0=start, tol=1e-7)
            except ArpackNoConvergence as error:
                maximum, modes = error.eigenvalues, error.eigenvectors
                if maximum is None or modes is None or not len(maximum):
                    raise
            if not np.any(maximum > 0):
                raise ValueError("Não foi encontrado modo elástico sob compressão.")
            results = []
            for index in np.argsort(maximum)[::-1]:
                if maximum[index] <= 0:
                    continue
                vector = triangular(modes[:, index], b"T").reshape(-1, 4)
                results.append((float(1 / maximum[index]), self.mode(vector[:, 1:3])))
            return results[0] if mode_count == 1 else results

        return at

    def mode(self, displacement):
        joints = sorted({i for left, right in self.sec.folds for i in range(left, right + 1)})
        p = self.sec.points[joints]
        p = p - p.mean(axis=0)
        measured = displacement[joints]
        centered = measured - measured.mean(axis=0)
        rigid = np.column_stack((-p[:, 1], p[:, 0]))
        angular = np.sum(centered * rigid) / np.sum(rigid**2)
        peak = np.linalg.norm(displacement, axis=1).max()
        fold = np.linalg.norm(measured, axis=1).max()
        deform = np.linalg.norm(centered - angular * rigid, axis=1).max()
        return deform / max(fold, 1e-30), fold / max(peak, 1e-30)


@lru_cache(maxsize=256)
def critical_loads(family, dimensions, elastic, nu, mirrored=False, distortional_length_mm=None):
    sec = section(family, dimensions, mirrored)
    strip = StripModel(sec, elastic, nu)
    geometry = dict(dimensions)
    equal_angle = family == "L Formado" and abs(geometry["d"] - geometry["bf"]) <= 1e-8 * max(
        geometry["d"], geometry["bf"]
    )
    wavelength = np.geomspace(
        min(f[0] for f in sec.flats) / 2,
        100 * np.ptp(sec.points, axis=0).max(),
        85,
    )
    stress = [np.full(len(sec.samples), 1000 / sec.area)]
    for index in (1, 0):
        stress.extend(sign * 1e6 * sec.samples[:, index] / sec.inertia[index, index] for sign in (1, -1))
    out = []
    for state in stress:
        solve = strip.curve(state, mode_count=8 if equal_angle else 1)

        def local_mode(length):
            candidates = solve(length)
            if not equal_angle:
                return candidates
            # A single-angle section has only one longitudinal fold, so the
            # usual fold-displacement test also accepts global flexural modes.
            # Identify local buckling from relative plate deformation and
            # search the higher eigenmodes that the first-mode-only sweep hid.
            return min(
                (candidate for candidate in candidates if candidate[1][0] >= 0.15),
                key=lambda candidate: candidate[0],
                default=(float("inf"), (0.0, 1.0)),
            )

        rows = [local_mode(length) for length in wavelength]
        local, distortional = [], []
        local_wave = 0.0
        for i in range(1, len(rows) - 1):
            if equal_angle and (
                not isfinite(rows[i - 1][0])
                or not isfinite(rows[i][0])
                or not isfinite(rows[i + 1][0])
            ):
                continue
            if rows[i][0] >= min(rows[i - 1][0], rows[i + 1][0]):
                continue
            optimum = minimize_scalar(
                lambda x, local_mode=local_mode: local_mode(np.exp(x))[0],
                bounds=np.log(wavelength[[i - 1, i + 1]]),
                method="bounded",
                options={"xatol": 0.002},
            )
            value, (deform, fold) = local_mode(np.exp(optimum.x))
            if isfinite(value) and (
                equal_angle or fold < 0.35 or (family == "L Formado" and deform >= 0.15)
            ):
                local.append(value)
                local_wave = max(local_wave, np.exp(optimum.x))
            elif deform >= 0.15 and family in LIPPED:
                distortional.append((value, np.exp(optimum.x)))
                local_wave = max(local_wave, np.exp(optimum.x))
        if equal_angle:
            if isfinite(rows[0][0]) and rows[0][0] < rows[1][0]:
                optimum = minimize_scalar(
                    lambda x: local_mode(np.exp(x))[0],
                    bounds=np.log(wavelength[:2]),
                    method="bounded",
                    options={"xatol": 0.002},
                )
                value, _mode = local_mode(np.exp(optimum.x))
                if isfinite(value):
                    local.append(value)
                    local_wave = max(local_wave, np.exp(optimum.x))
        local_value = min(local, default=None)
        if not distortional and family in LIPPED:
            for i, (value, (deform, fold)) in enumerate(rows):
                if wavelength[i] <= local_wave:
                    continue
                if fold >= 0.35 and deform < 0.15:
                    break
                if fold >= 0.5 and i > 0:
                    lo, hi = max(wavelength[i - 1], local_wave), wavelength[i]
                    for _ in range(14):
                        middle = np.sqrt(lo * hi)
                        if solve(middle)[1][1] >= 0.5:
                            hi = middle
                        else:
                            lo = middle
                    distortional.append((solve(hi)[0], hi))
                    break
        dist_value = None
        if distortional:
            dist_value, dist_wave = min(distortional, key=lambda item: item[0])
            if distortional_length_mm is not None and distortional_length_mm < dist_wave:
                dist_value = solve(distortional_length_mm)[0]
        out.append((local_value, dist_value))
    return tuple(out)
