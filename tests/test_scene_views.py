"""Scene views preserve independent visibility without changing structural data."""

import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from osa.model import StructuralModel
from osa.rendering.batched_renderer import prepare_scene_geometry
from osa.rendering.scene_batched import StructureScene


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def _model() -> StructuralModel:
    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_node("N3", 2, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N2", "N3")
    return model


def test_scene_views_round_trip_with_independent_hidden_members(tmp_path):
    model = _model()
    structural_revision = model.revision
    model.add_scene_view("Esquerda")
    model.set_scene_members_hidden({"B1"}, True)
    model.add_scene_view("Direita")
    model.set_scene_members_hidden({"B2"}, True)

    path = tmp_path / "scene-views.osa"
    model.save(path)
    restored = StructuralModel()
    restored.load(path)

    assert restored.active_scene_view == "Direita"
    assert restored.scene_views == {
        "Completo": set(), "Esquerda": {"B1"}, "Direita": {"B2"},
    }
    assert set(restored.bars) == {"B1", "B2"}
    assert model.revision == structural_revision

    restored.set_scene_members_hidden({"B2"}, False)
    assert restored.scene_views["Esquerda"] == {"B1"}
    restored.select_scene_view("Esquerda")
    restored.show_all_scene_members()
    assert restored.scene_views["Esquerda"] == set()


def test_hidden_nodes_follow_all_connected_members():
    model = _model()
    model.add_scene_view("Vista")
    scene = SimpleNamespace(_model=model)
    model.set_scene_members_hidden({"B1"}, True)
    hidden = StructureScene._scene_hidden_members(scene)
    assert StructureScene._scene_visible_node_names(scene, hidden) == {"N2", "N3"}
    model.set_scene_members_hidden({"B2"}, True)
    hidden = StructureScene._scene_hidden_members(scene)
    assert StructureScene._scene_visible_node_names(scene, hidden) == set()


def _add_plate(model):
    return model.add_plate(((0., 1., 2.), (2., 1., 2.), (2., 2., 2.), (0., 2., 2.)))


def test_plate_visibility_round_trip_rename_reveal_and_remove(tmp_path):
    model = _model()
    plate = _add_plate(model)
    revision = model.revision
    model.set_scene_plates_hidden({plate.name}, True)
    assert model.scene_view_hidden_plates["Completo"] == set()
    model.add_scene_view("Vista")
    model.set_scene_plates_hidden({plate.name}, True)
    model.rename_scene_view("Vista", "Sem placas")
    path = tmp_path / "placas.osa"
    model.save(path)
    restored = StructuralModel()
    restored.load(path)
    assert restored.scene_view_hidden_plates["Sem placas"] == {plate.name}
    assert set(restored.plates) == {plate.name}
    restored.set_scene_plates_hidden({plate.name}, False)
    assert restored.scene_view_hidden_plates["Sem placas"] == set()
    restored.set_scene_plates_hidden({plate.name}, True)
    restored.show_all_scene_members()
    assert restored.scene_view_hidden_plates["Sem placas"] == set()
    restored.set_scene_plates_hidden({plate.name}, True)
    restored.remove_plate(plate.name)
    assert restored.scene_view_hidden_plates["Sem placas"] == set()
    restored.remove_scene_view("Sem placas")
    assert restored.scene_view_hidden_plates == {"Completo": set()}
    assert model.revision == revision


def test_split_and_join_plates_keep_visibility():
    model = _model()
    plate = _add_plate(model)
    model.add_scene_view("Vista")
    model.set_scene_plates_hidden({plate.name}, True)
    first, second = model.split_plate(plate.name, (1., 1., 2.), (1., 2., 2.))
    assert model.scene_view_hidden_plates["Vista"] == {first.name, second.name}
    merged = model.join_plates(first.name, second.name)
    assert model.scene_view_hidden_plates["Vista"] == {merged.name}


@pytest.mark.parametrize("prepared", [False, True])
def test_hidden_plate_is_visible_and_selectable_only_when_revealing(qt_app, prepared):
    model = _model()
    plate = _add_plate(model)
    model.add_scene_view("Vista")
    model.set_scene_plates_hidden({plate.name}, True)
    scene = StructureScene()
    try:
        geometry = prepare_scene_geometry(model) if prepared else None
        scene.render_model(model, prepared_geometry=geometry)
        assert not scene._plate_actors[plate.name].GetVisibility()
        assert not scene._plate_edge_actors[plate.name].GetVisibility()
        if plate.name in scene._plate_fe_mesh_actors:
            assert not scene._plate_fe_mesh_actors[plate.name].GetVisibility()
        assert not scene._scene_plate_selectable(plate.name)
        assert scene._scene_filtered_model().plates == {}
        assert not set(plate.vertex_nodes).intersection(scene._node_batch.names)
        assert scene._plates_in_rectangle(-10000, -10000, 10000, 10000, crossing=False) == set()
        scene.set_scene_selection_mode("reveal")
        assert scene._plate_actors[plate.name].GetVisibility()
        assert scene._plate_actors[plate.name].GetProperty().GetOpacity() == pytest.approx(.3)
        assert scene._scene_plate_selectable(plate.name)
        assert scene._plates_in_rectangle(-10000, -10000, 10000, 10000, crossing=False) == {plate.name}
        scene._selected_elements = (("plate", plate.name),)
        scene._validate_selection()
        assert scene._selected_elements == (("plate", plate.name),)
        model.set_scene_plates_hidden({plate.name}, False)
        scene.set_scene_selection_mode(None)
        assert scene._plate_actors[plate.name].GetVisibility()
        assert set(plate.vertex_nodes).issubset(scene._node_batch.names)
        scene.set_scene_selection_mode("hide")
        assert scene._scene_plate_selectable(plate.name)
        scene._selected_elements = (("plate", plate.name),)
        scene._validate_selection()
        assert scene._selected_elements == (("plate", plate.name),)
    finally:
        scene.close()


def test_memorial_geometry_has_two_images_for_each_saved_visibility_view(tmp_path, monkeypatch):
    from osa.reports import figures
    from osa.reports.structure_report import StructureReportBuilder

    model = _model()
    plate = _add_plate(model)
    model.add_scene_view("Sem placas")
    model.set_scene_plates_hidden({plate.name}, True)
    model.add_scene_view("Sem B2")
    model.set_scene_members_hidden({"B2"}, True)
    captured = []

    def render(filtered, destination, **kwargs):
        captured.append((set(filtered.bars), set(filtered.plates), set(filtered.nodes), destination.name))

    monkeypatch.setattr(figures, "render_model_view", render)
    tex = StructureReportBuilder(model)._geometry_section(tmp_path)
    assert len(captured) == 6
    assert all(row[0] == {"B1", "B2"} and row[1] == {plate.name} for row in captured[:2])
    assert all(row[0] == {"B1", "B2"} and not row[1] for row in captured[2:4])
    assert all(not set(plate.vertex_nodes).intersection(row[2]) for row in captured[2:4])
    assert all(row[0] == {"B1"} and row[1] == {plate.name} for row in captured[4:])
    assert all("N3" not in row[2] for row in captured[4:])
    assert captured[0][3] == "geometria_3d.pdf" and captured[1][3] == "geometria_planta.pdf"
    for name in ("Completo", "Sem placas", "Sem B2"):
        assert f"\\subsection{{{name}}}" in tex
    assert model.active_scene_view == "Sem B2"
    assert set(model.bars) == {"B1", "B2"} and set(model.plates) == {plate.name}


@pytest.mark.parametrize("mode,modes", [
    ("analytic", ("analytic",)), ("executive", ("executive",)), ("both", ("analytic", "executive")),
])
def test_geometry_modes_and_seven_directions_follow_saved_visibility(tmp_path, monkeypatch, mode, modes):
    from osa.reports import figures
    from osa.reports.geometry_options import GEOMETRY_VIEWS
    from osa.reports.structure_report import ReportOptions, StructureReportBuilder

    model = _model()
    plate = _add_plate(model)
    model.add_scene_view("Sem placas")
    model.set_scene_plates_hidden({plate.name}, True)
    images, executive_images = [], []

    def render(filtered, destination, **kwargs):
        images.append((set(filtered.plates), destination, kwargs))

    def executive(filtered, direction, destination, **kwargs):
        executive_images.append((set(filtered.plates), direction, destination))

    monkeypatch.setattr(figures, "render_model_view", render)
    monkeypatch.setattr(figures, "render_executive_model_image", executive)
    options = ReportOptions(geometry_model_mode=mode, geometry_views=tuple(item[0] for item in GEOMETRY_VIEWS))
    tex = StructureReportBuilder(model, options)._geometry_section(tmp_path)
    assert len(images) == 2 * 7 * len(modes)
    assert ("As representações analíticas" in tex) == ("analytic" in modes)
    assert ("representações executivas" in tex) == ("executive" in modes)
    assert "As vistas parciais incluídas" in tex
    assert len({path.name for _, path, _ in images}) == len(images)
    for visibility_index in range(2):
        offset = visibility_index * 7 * len(modes)
        for view_index, (_key, label, view, direction) in enumerate(GEOMETRY_VIEWS):
            for mode_index, expected_mode in enumerate(modes):
                plates, _path, kwargs = images[offset + view_index * len(modes) + mode_index]
                assert plates == ({plate.name} if visibility_index == 0 else set())
                assert kwargs["model_mode"] == expected_mode
                assert kwargs["view"] == figures.VIEWS[view]
                assert kwargs["cover_rendering"] is True
                assert kwargs["show_global_axes"] is False
                assert f"Vista {label.lower()} do modelo" in tex
    if "executive" in modes:
        assert len(executive_images) == 14
        assert [direction for _, direction, _ in executive_images[:7]] == [item[3] for item in GEOMETRY_VIEWS]
        assert all(not plates for plates, _, _ in executive_images[7:])
    else:
        assert not executive_images
    options.geometry_scene_views = {"Sem placas": {"enabled": False, "model_mode": "both"}}
    tex = StructureReportBuilder(model, options)._geometry_section(tmp_path)
    assert "As vistas parciais incluídas" not in tex
    assert ("As representações analíticas" in tex) == ("analytic" in modes)
    assert ("representações executivas" in tex) == ("executive" in modes)


@pytest.mark.parametrize("direction", ["ISO-SE", "TOP", "BOTTOM", "EAST", "WEST", "NORTH", "SOUTH"])
def test_executive_geometry_renders_all_camera_directions(qt_app, tmp_path, direction):
    from PIL import Image
    from osa.reports.figures import render_executive_model_image

    model = _model()
    _add_plate(model)
    destination = tmp_path / f"{direction}.png"
    render_executive_model_image(model, direction, destination)
    with Image.open(destination) as image:
        pixels = np.asarray(image.convert("RGB"))
    assert pixels.shape[:2] == (1000, 1500)
    assert np.count_nonzero(np.min(pixels, axis=2) < 220) > 100


def test_each_visibility_view_has_its_own_geometry_options(tmp_path, monkeypatch):
    from osa.reports import figures
    from osa.reports.structure_report import ReportOptions, StructureReportBuilder

    model = _model()
    plate = _add_plate(model)
    model.add_scene_view("Sem placas")
    model.set_scene_plates_hidden({plate.name}, True)
    model.add_scene_view("Omitida")
    rendered, directions = [], []
    monkeypatch.setattr(
        figures, "render_model_view",
        lambda model, path, **kwargs: rendered.append((set(model.plates), kwargs)),
    )
    monkeypatch.setattr(
        figures, "render_executive_model_image",
        lambda model, direction, path: directions.append(direction),
    )
    options = ReportOptions(geometry_scene_views={
        "Completo": {"enabled": True, "views": ["top", "bottom"],
                     "direction_modes": {"top": "analytic", "bottom": "both"}},
        "Sem placas": {"enabled": True, "views": ["west", "north"],
                       "direction_modes": {"west": "analytic", "north": "executive"}},
        "Omitida": {"enabled": False, "model_mode": "both", "views": ["isometric"]},
    })
    tex = StructureReportBuilder(model, options)._geometry_section(tmp_path)
    assert len(rendered) == 5
    assert rendered[0][0] == {plate.name} and rendered[0][1]["model_mode"] == "analytic"
    assert [kwargs["model_mode"] for _, kwargs in rendered] == [
        "analytic", "analytic", "executive", "analytic", "executive",
    ]
    assert all(plates == {plate.name} for plates, _ in rendered[:3])
    assert all(not plates for plates, _ in rendered[3:])
    assert directions == ["BOTTOM", "NORTH"]
    assert "Omitida" not in tex
    assert "Vista superior do modelo analítico" in tex
    assert "Vista inferior do modelo analítico" in tex and "Vista inferior do modelo executivo" in tex
    assert "Vista oeste do modelo analítico" in tex


def test_split_member_keeps_its_view_visibility():
    model = _model()
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B1"}, True)
    model.split_bar("B1", ("N4",), ("B1a", "B1b"))
    assert model.scene_views["Vista"] == {"B1a", "B1b"}


def test_scene_renders_only_visible_members_and_previews_hidden_ones(qt_app):
    model = _model()
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B1"}, True)
    scene = StructureScene()
    scene.render_model(model)
    assert scene._member_batch.names == ("B2",)
    assert scene._node_batch.names == ("N2", "N3")

    targets = scene._pick_projection_data()[3]
    selectable = scene._pick_projection_data()[6]
    assert not bool(dict(zip(targets, selectable))[("bar", "B1")])

    scene.set_scene_selection_mode("reveal")
    assert scene._reveal_preview_line_actor is not None
    assert scene._reveal_preview_line_actor.GetProperty().GetOpacity() == pytest.approx(0.7)
    targets = scene._pick_projection_data()[3]
    selectable = scene._pick_projection_data()[6]
    assert not bool(dict(zip(targets, selectable))[("bar", "B2")])
    assert bool(dict(zip(targets, selectable))[("bar", "B1")])


def test_open_prepares_saved_scene_view_batches_for_first_switch(qt_app):
    model = _model()
    model.add_scene_view("Esquerda")
    model.set_scene_members_hidden({"B1"}, True)
    model.add_scene_view("Direita")
    model.set_scene_members_hidden({"B2"}, True)
    model.select_scene_view("Completo")

    prepared = prepare_scene_geometry(model, solid_positioning_enabled=False)
    assert set(prepared.filtered_member_batches) == {frozenset({"B2"}), frozenset({"B1"})}

    scene = StructureScene()
    scene.render_model(model, prepared_geometry=prepared)
    assert set(scene._filtered_member_batches) == set(prepared.filtered_member_batches)

    model.select_scene_view("Esquerda")
    scene.render_model(model)
    assert scene._member_batch.names == ("B2",)

    scene.set_scene_selection_mode(None)
    model.set_scene_members_hidden({"B2"}, True)
    scene.render_model(model)
    assert scene._member_batch.names == ()
    assert scene._node_batch.names == ()

    model.select_scene_view("Completo")
    scene.render_model(model)
    assert scene._member_batch.names == ("B1", "B2")
    assert scene._node_batch.names == ("N1", "N2", "N3")
    scene.close()


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("initial_view", ["Completo", "Vista"])
def test_switches_reuse_geometry_including_when_opened_in_a_filtered_view(qt_app, monkeypatch, prepared, initial_view):
    model = _model()
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B1"}, True)
    model.select_scene_view(initial_view)
    scene = StructureScene()
    try:
        geometry = prepare_scene_geometry(model) if prepared else None
        scene.render_model(model, prepared_geometry=geometry)
        source = scene._scene_member_source
        camera = scene._camera_state()

        def unexpected_build(*args, **kwargs):
            pytest.fail("Changing a view must reuse the prepared member geometry")

        monkeypatch.setattr(scene._member_renderer, "build", unexpected_build)
        for name in ("Vista", "Completo", "Vista", "Completo"):
            model.select_scene_view(name)
            scene.render_model(model)
            assert scene._member_batch.names == (("B2",) if name == "Vista" else ("B1", "B2"))
            assert scene._scene_member_source is source
            assert scene._camera_state() == camera
        model.select_scene_view("Vista")
        model.set_scene_members_hidden({"B2"}, True)
        scene.render_model(model)
        assert scene._member_batch.names == ()
        assert scene._node_batch.names == ()
        model.show_all_scene_members()
        scene.render_model(model)
        assert scene._member_batch.names == ("B1", "B2")
    finally:
        scene.close()


def test_view_geometry_is_invalidated_after_edits_to_hidden_members(qt_app):
    model = _model()
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B1"}, True)
    scene = StructureScene()
    try:
        scene.render_model(model)
        source = scene._scene_member_source
        model.update_node("N1", -2.0, 1.0, 0.0)
        model.update_member_color("B1", "#ff0000")
        # The displayed member is unchanged, but the complete source is stale.
        scene.render_model(model)
        model.select_scene_view("Completo")
        scene.render_model(model)
        assert scene._scene_member_source is not source
        np.testing.assert_allclose(scene._member_batch.lines.points[0], (-2.0, 1.0, 0.0))
        np.testing.assert_array_equal(scene._member_batch.lines.cell_data["rgb"][0], (255, 0, 0))
        scene.set_solid_members_visible(True)
        model.select_scene_view("Vista")
        scene.render_model(model)
        assert scene._member_batch.names == ("B2",)
    finally:
        scene.close()


def test_scene_switch_keeps_incremental_edits_to_the_complete_batch(qt_app, monkeypatch):
    model = _model()
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B2"}, True)
    model.select_scene_view("Completo")
    scene = StructureScene()
    try:
        scene.render_model(model)
        model.update_node("N1", -1.0, 0.0, 0.0)
        model.update_member_color("B1", "#ff0000")
        scene.refresh_model_changes(model)

        def unexpected_build(*args, **kwargs):
            pytest.fail("The complete batch already contains the incremental edits")

        monkeypatch.setattr(scene._member_renderer, "build", unexpected_build)
        for name in ("Vista", "Completo"):
            model.select_scene_view(name)
            scene.render_model(model)
            np.testing.assert_allclose(scene._member_batch.lines.points[0], (-1.0, 0.0, 0.0))
            np.testing.assert_array_equal(scene._member_batch.lines.cell_data["rgb"][0], (255, 0, 0))
    finally:
        scene.close()
