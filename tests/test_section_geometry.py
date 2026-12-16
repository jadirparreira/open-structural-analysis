import re

import numpy as np
import pytest
import vtk

from osa.rendering.solid_member_renderer import SolidMemberRenderer
from osa.sections import calculate_section_properties, section_shape
from osa.sections.contours import cartola_formed_svg_path, polygon_properties
from osa.ui.section_panel import _section_shape_preview_path
from osa.verification.cold_formed_buckling import section as formed_section


@pytest.mark.parametrize(
    ("family", "geometry"),
    (
        ("W Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8}),
        ("T Laminado", {"d": 100, "bf": 100, "tw": 6, "tf": 8}),
        ("C Formado", {"d": 100, "bf": 50, "c": 10, "t": 2}),
        ("Tubular Circular", {"D": 100, "t": 3}),
        ("Retangular Vazado", {"b": 200, "h": 400, "t": 40}),
        ("Tipo L", {"b": 200, "h": 400, "t": 40}),
    ),
)
def test_section_shape_supports_solid_and_hollow_families(family, geometry):
    shape = section_shape(family, geometry)

    assert shape is not None
    assert all(len(loop) >= 3 for loop in shape.loops)
    assert shape.bounds[0] < shape.bounds[1]
    assert shape.bounds[2] < shape.bounds[3]


def test_section_shape_centers_hollow_section_at_its_composite_centroid():
    shape = section_shape("Tubular Circular", {"D": 100, "t": 3})

    assert shape is not None
    assert len(shape.loops) == 2
    assert shape.centroid == pytest.approx((0.0, 0.0), abs=1e-10)


def test_formed_hat_contour_uses_tangent_inside_and_outside_bend_radii():
    dimensions = {"d": 100.0, "bf": 80.0, "c": 15.0, "t": 2.0}
    path = cartola_formed_svg_path(**dimensions)
    radii = [float(value) for value in re.findall(r"A ([\d.]+),", path)]

    assert radii == pytest.approx((2.0, 4.0, 4.0, 2.0, 4.0, 2.0, 2.0, 4.0))

    shape = section_shape("Cartola Formado", dimensions, arc_steps=64)
    assert shape is not None
    area = polygon_properties(shape.loops[0])[0]
    expected_area = dimensions["t"] * (
        2.0 * (dimensions["c"] - 2.0 * dimensions["t"])
        + 2.0 * (dimensions["d"] - 4.0 * dimensions["t"])
        + dimensions["bf"] - 4.0 * dimensions["t"]
        + 3.0 * np.pi * dimensions["t"]
    )

    assert area == pytest.approx(expected_area, abs=0.03)
    assert shape.centroid[0] == pytest.approx(0.0, abs=1e-8)
    assert shape.centroid[1] > 0.0
    assert shape.bounds[3] - shape.bounds[2] == pytest.approx(dimensions["d"])

    analysis = formed_section("Cartola Formado", tuple(sorted(dimensions.items())))
    assert shape.centroid[1] == pytest.approx(analysis.centerline_centroid[1], abs=0.02)


def test_formed_hat_requires_enough_lip_length_for_the_bend_radius():
    dimensions = {"d": 100.0, "bf": 80.0, "c": 3.0, "t": 2.0}

    with pytest.raises(ValueError, match="c > 2t"):
        cartola_formed_svg_path(**dimensions)
    with pytest.raises(ValueError, match="c > 2t"):
        calculate_section_properties("Cartola Formado", dimensions)


@pytest.mark.parametrize(
    ("family", "geometry"),
    (
        ("W Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8}),
        ("HP Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8}),
        ("I Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8}),
        ("U Laminado", {"d": 200, "bf": 75, "tw": 6, "tf": 8}),
        ("L Laminado", {"b": 50, "t": 5}),
        ("T Laminado", {"d": 100, "bf": 100, "tw": 6, "tf": 8}),
        ("U Formado", {"d": 100, "bf": 50, "t": 2}),
        ("C Formado", {"d": 100, "bf": 50, "c": 10, "t": 2}),
        ("Z Formado", {"d": 100, "bf": 50, "t": 2}),
        ("Z90 Formado", {"d": 100, "bf": 50, "c": 15, "t": 2}),
        ("L Formado", {"d": 60, "bf": 50, "t": 2}),
        ("Cartola Formado", {"d": 100, "bf": 80, "c": 15, "t": 2}),
        ("Tubular Circular", {"D": 100, "t": 3}),
        ("Tubular Quadrado", {"b": 100, "t": 3}),
        ("Tubular Retangular", {"b": 120, "h": 80, "t": 3}),
        ("Barra Circular", {"d": 20}),
        ("Barra Redonda", {"d": 20}),
        ("Barra Quadrada", {"b": 20}),
        ("Barra Retangular", {"b": 20, "h": 30}),
        ("Quadrada", {"b": 20}),
        ("Retangular", {"b": 200, "h": 400}),
        ("Circular", {"d": 200}),
        ("Tipo L", {"b": 200, "h": 400, "t": 40}),
        ("Tipo T", {"b": 200, "h": 400, "t": 40}),
        ("Tipo I", {"b": 200, "h": 400, "t": 40}),
        ("Tipo U", {"b": 200, "h": 400, "t": 40}),
        ("Tipo +", {"b": 200, "h": 400, "t": 40}),
        ("Retangular Vazado", {"b": 200, "h": 400, "t": 40}),
        ("Circular Vazado", {"d": 200, "t": 30}),
    ),
)
def test_section_panel_preview_maps_calculator_geometry_for_every_family(family, geometry):
    shape = section_shape(family, geometry)
    path = _section_shape_preview_path(shape, 260.0, 150.0)
    coordinates = [
        (float(x), float(y))
        for x, y in re.findall(r"[ML] (-?[\d.]+),(-?[\d.]+)", path)
    ]

    assert shape is not None
    assert path.count("M ") == len(shape.loops)
    assert coordinates
    assert min(x for x, _y in coordinates) >= 21.0
    assert max(x for x, _y in coordinates) <= 239.0
    assert min(y for _x, y in coordinates) >= 21.0
    assert max(y for _x, y in coordinates) <= 129.0


def test_section_shape_mirror_z_reflects_the_centered_profile():
    original = section_shape("L Formado", {"d": 60, "bf": 50, "t": 2})
    mirrored = section_shape("L Formado", {"d": 60, "bf": 50, "t": 2}, mirror_z=True)

    assert original is not None and mirrored is not None
    assert mirrored.bounds == pytest.approx(
        (-original.bounds[1], -original.bounds[0], original.bounds[2], original.bounds[3])
    )
    for original_loop, mirrored_loop in zip(original.loops, mirrored.loops):
        for (original_y, original_z), (mirrored_y, mirrored_z) in zip(original_loop, mirrored_loop):
            assert mirrored_y == pytest.approx(-original_y)
            assert mirrored_z == pytest.approx(original_z)


@pytest.mark.parametrize(
    ("family", "geometry"),
    (
        ("Tubular Quadrado", {"b": 100, "t": 3}),
        ("Tubular Retangular", {"b": 120, "h": 80, "t": 3}),
    ),
)
def test_rectangular_tubes_keep_rounded_outer_and_inner_corners(family, geometry):
    shape = section_shape(family, geometry)

    assert shape is not None
    assert len(shape.loops) == 2
    assert len(shape.loops[0]) > 4
    assert len(shape.loops[1]) > 4
    assert not any(abs(abs(y) - max(abs(point[0]) for point in shape.loops[0])) < 1e-9
                   and abs(abs(z) - max(abs(point[1]) for point in shape.loops[0])) < 1e-9
                   for y, z in shape.loops[0])


def test_rectangular_tube_caps_keep_the_inner_opening():
    shape = section_shape("Tubular Quadrado", {"b": 100, "t": 3})
    assert shape is not None
    mesh = SolidMemberRenderer()._mesh_for(shape)

    faces = mesh.faces
    offset = 0
    center_covering_caps = 0
    while offset < len(faces):
        count = int(faces[offset])
        ids = faces[offset + 1:offset + 1 + count]
        points = mesh.points[ids]
        if count == 3 and np.allclose(points[:, 0], 0.0):
            first, second, third = points[:, 1:]
            denominator = (
                (second[1] - third[1]) * (first[0] - third[0])
                + (third[0] - second[0]) * (first[1] - third[1])
            )
            barycentric = (
                ((second[1] - third[1]) * -third[0] + (third[0] - second[0]) * -third[1])
                / denominator,
                ((third[1] - first[1]) * -third[0] + (first[0] - third[0]) * -third[1])
                / denominator,
            )
            if barycentric[0] >= 0 and barycentric[1] >= 0 and sum(barycentric) <= 1:
                center_covering_caps += 1
        offset += count + 1

    assert center_covering_caps == 0


def test_solid_mesh_is_unit_length_and_cached_by_section_shape():
    renderer = SolidMemberRenderer()
    shape = section_shape("W Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8})

    assert shape is not None
    first = renderer._mesh_for(shape)
    second = renderer._mesh_for(shape)
    edges = renderer._edge_mesh_for(shape)

    assert first is second
    assert first.bounds[0] == pytest.approx(0.0)
    assert first.bounds[1] == pytest.approx(1.0)
    assert first.n_cells > 0
    assert edges.n_cells < 3 * len(shape.loops[0])
    assert {edges.GetCellType(index) for index in range(edges.n_cells)} == {3}


def test_feature_edges_remove_longitudinal_facets_from_circular_tubes():
    renderer = SolidMemberRenderer()
    shape = section_shape("Tubular Circular", {"D": 100, "t": 3})

    assert shape is not None
    edges = renderer._edge_mesh_for(shape)

    # The outer and inner cap boundaries remain visible, while the small
    # angular changes around the circular wall are below the feature limit.
    assert edges.n_cells == 2 * sum(len(loop) for loop in shape.loops)
    assert renderer._build_curve_transition_mesh(shape).n_lines == 0
    assert renderer.longitudinal_edge_indices(shape) == ((), ())


@pytest.mark.parametrize(
    ("family", "geometry"),
    (
        ("W Laminado", {"d": 200, "bf": 100, "tw": 6, "tf": 8}),
        ("U Formado", {"d": 100, "bf": 50, "t": 2}),
    ),
)
def test_curved_profiles_keep_edges_at_curve_transitions(family, geometry):
    renderer = SolidMemberRenderer()
    shape = section_shape(family, geometry)

    assert shape is not None
    transition_edges = renderer._build_curve_transition_mesh(shape)

    # Each profile has four curved runs, and every run contributes its start
    # and end edge even when two runs share one smooth sequence of samples.
    assert transition_edges.n_lines == 8
    assert sum(map(len, renderer.longitudinal_edge_indices(shape))) > 8


def test_circular_solid_has_a_camera_dependent_silhouette():
    renderer = SolidMemberRenderer()
    shape = section_shape("Barra Circular", {"d": 100})

    assert shape is not None
    camera = vtk.vtkCamera()
    camera.SetPosition(4.0, 3.0, 2.0)
    camera.SetFocalPoint(0.0, 0.0, 0.0)
    silhouette = renderer.silhouette_for(renderer._mesh_for(shape), camera)

    assert silhouette.n_lines > 0
    assert silhouette.n_cells == silhouette.n_lines
