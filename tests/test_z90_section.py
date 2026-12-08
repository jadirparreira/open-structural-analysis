import numpy as np
import pytest

from osa.analysis.pynite.model_builder import ModelBuilder
from osa.data import CatalogLoader
from osa.model import StructuralModel
from osa.sections import calculate_section_properties, section_shape
from osa.sections.contours import polygon_properties


def test_z90_geometry_properties_and_mirror():
    geometry = {"d": 200, "bf": 75, "c": 20, "t": 2}
    properties = calculate_section_properties("Z90 Formado", geometry)
    shape = section_shape("Z90 Formado", geometry, arc_steps=24)
    mirrored = section_shape("Z90 Formado", geometry, mirror_z=True)
    area, _, _, iy, iz, _ = polygon_properties(shape.loops[0])
    assert properties.area_mm2 == pytest.approx(753.70, rel=3e-4)
    assert area == pytest.approx(properties.area_mm2, rel=1e-4)
    assert iy == pytest.approx(properties.iy_mm4, rel=1e-4)
    assert iz == pytest.approx(properties.iz_mm4, rel=1e-4)
    assert mirrored.bounds == pytest.approx((-shape.bounds[1], -shape.bounds[0], shape.bounds[2], shape.bounds[3]))
    assert "Z90 Formado" in {item["name"] for item in CatalogLoader().section_families("Aço")}


@pytest.mark.parametrize(
    "geometry",
    [
        {"d": 40, "bf": 75, "c": 20, "t": 2},
        {"d": 200, "bf": 2, "c": 20, "t": 2},
        {"d": 200, "bf": 75, "c": 0, "t": 2},
    ],
)
def test_z90_rejects_invalid_geometry(geometry):
    with pytest.raises(ValueError):
        calculate_section_properties("Z90 Formado", geometry)
    with pytest.raises(ValueError):
        section_shape("Z90 Formado", geometry)


@pytest.mark.parametrize("mirrored", [False, True])
def test_z90_analysis_rotates_stiffness_and_returns_drawing_axis_forces(mirrored):
    from osa.analysis import AnalysisRequest
    from osa.analysis.pynite import PyniteAdapter
    from osa.services import ActionService

    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 3, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_node_supports("N1", (True,) * 6)
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("B1", "Z90 Formado")
    model.update_member_profile("B1", "Z90 200", {"d": 200, "bf": 75, "c": 20, "t": 2})
    model.update_member_section_mirrored("B1", mirrored)
    ActionService(model).add_node_force("N2", "Z", -10.0, "Caso")
    built = ModelBuilder().build(model)
    assert abs(built._osa_principal_offsets["B1"]) > 10
    result = PyniteAdapter().run(model, AnalysisRequest())[0]
    props = calculate_section_properties("Z90 Formado", model.bars["B1"].geometry_dict(), mirror_z=mirrored)
    inertia = np.array([[props.iz_mm4, props.iyz_mm4], [props.iyz_mm4, props.iy_mm4]]) * 1e-12
    e = model.materials["ASTM A36"][0]
    expected = 3**3 / (3 * e) * np.linalg.solve(inertia, [0.0, -10.0])
    node = result.node_results["N2"]
    assert [node["DY"], node["DZ"]] == pytest.approx(expected)
    start = result.member_results["B1"]["start"]
    assert start["moment_y"] == pytest.approx(30.0)
    assert start["moment_z"] == pytest.approx(0.0, abs=1e-9)
    assert start["shear_y"] == pytest.approx(0.0, abs=1e-9)
