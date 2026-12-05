"""Graphical commands consume the same selection as Ctrl-click and rectangles."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog

from osa.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def application_window(qt_app):
    window = MainWindow()
    yield window
    window.scene.plotter.close()
    window.hide()
    window.deleteLater()
    qt_app.processEvents()


@pytest.fixture
def window(application_window):
    window = application_window
    window._reset_model_state()
    for index in range(1, 5):
        window.model.add_node(f"N{index}", index - 1, 0, 0)
    for index in range(1, 4):
        window.model.add_bar(f"B{index}", f"N{index}", f"N{index + 1}")
    window.selected_action_name = "Caso"
    window.set_member_direction_normalization_enabled(False)
    window.scene.render_model(window.model)
    return window


def select(window, *targets):
    window.scene.set_selection_highlight(targets)
    window.scene.selection_changed.emit(tuple(targets))


def ctrl_click(window, monkeypatch, target):
    scene = window.scene
    monkeypatch.setattr(scene._orientation_widget, "is_pointer_over", lambda *_: False)
    monkeypatch.setattr(scene, "_pick", lambda: target)
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        event = QMouseEvent(
            kind, QPointF(100, 100), QPointF(100, 100), QPointF(100, 100),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
        )
        assert scene.eventFilter(scene.plotter, event)


def enter(window):
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert window.scene.eventFilter(window.scene.plotter, event)


def click(window, target):
    window.scene.set_selection_highlight((target,))
    window.scene.element_clicked.emit(*target, window.scene.element_center(*target))


def test_copy_keeps_preselection_and_ctrl_toggles_then_copies_twice(window, monkeypatch):
    select(window, ("node", "N4"), ("bar", "B1"), ("bar", "B2"))
    window.start_copy_elements()
    assert window._copy_elements_selection == [("node", "N4"), ("bar", "B1"), ("bar", "B2")]
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    assert window.selected_elements == [("node", "N4"), ("bar", "B1")]
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    enter(window)
    assert window._command_mode == "copy_elements_reference_placement"
    window._handle_copy_placement_point((0, 0, 0))
    window._handle_copy_placement_point((0, 5, 0))
    assert len(window.model.bars) == 5
    assert len(window.model.nodes) == 8
    window._handle_copy_placement_point((0, 5, 0))
    assert len(window.model.bars) == 5
    window._handle_copy_placement_point((0, 10, 0))
    assert len(window.model.bars) == 7
    assert window._copy_elements_selection == [("node", "N4"), ("bar", "B1"), ("bar", "B2")]
    window.cancel_member_placement()
    assert window._command_mode is None
    assert not window.scene._placement_active()


def test_copy_normal_click_replaces_selection_and_empty_click_clears(window):
    window.start_copy_elements()
    click(window, ("bar", "B1"))
    click(window, ("bar", "B2"))
    assert window._copy_elements_selection == [("bar", "B2")]
    window.scene.empty_clicked.emit()
    enter(window)
    assert window._copy_elements_selection == []
    assert window.scene._selected_elements == ()
    assert window._command_mode == "copy_elements_selection"


def test_copy_accepts_ctrl_rectangle(window, monkeypatch):
    window.start_copy_elements()
    scene = window.scene
    monkeypatch.setattr(scene._orientation_widget, "is_pointer_over", lambda *_: False)
    targets = (("bar", "B1"), ("bar", "B2"), ("node", "N4"))
    monkeypatch.setattr(scene, "_elements_in_rectangle", lambda *_: targets)
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(10, 10), QPointF(10, 10),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(100, 100), QPointF(100, 100), QPointF(100, 100),
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
    )
    assert scene.eventFilter(scene.plotter, press)
    assert scene.eventFilter(scene.plotter, release)
    assert window.selected_elements == list(targets)
    enter(window)
    assert window._command_mode == "copy_elements_reference_placement"


def test_detailing_commands_pick_through_node_components(window):
    scene = window.scene

    window.start_connect_member_ends()
    assert scene._node_component_pick_through
    window.cancel_member_placement()
    assert not scene._node_component_pick_through

    window.start_detail_subtraction()
    assert scene._node_component_pick_through
    window.cancel_member_placement()
    assert not scene._node_component_pick_through

    window.start_member_endpoint_alignment()
    assert scene._node_component_pick_through
    window.cancel_member_placement()
    assert not scene._node_component_pick_through

    scene._node_component_pick_through = True
    assert scene._pick_node_component((0, 0)) is None
    scene._node_component_pick_through = False


@pytest.mark.parametrize("with_edge_bar", [False, True])
def test_plate_endpoint_aligns_to_disconnected_bar_face(window, with_edge_bar):
    import numpy as np

    from osa.model import StructuralModel
    from osa.persistence.project_serializer import ProjectSerializer

    model = window.model
    supports = (("bar", "B1"),) if with_edge_bar else ()
    if not with_edge_bar:
        model.remove_bar("B1")
    plate = model.add_plate(
        ((0, 0, 0), (1, 0, 0), (1, 2, 0), (0, 2, 0)),
        supports=supports, thickness_mm=100,
    )
    model.add_node("T1", 0, -1, 0)
    model.add_node("T2", 1, -1, 0)
    model.add_bar("Target", "T1", "T2")
    window.scene.render_model(model)
    window.start_member_endpoint_alignment()
    click(window, ("plate", plate.name))
    window.scene.solid_face_clicked.emit(
        ("bar", "Target", 0, (0.5, -0.9, 0), (0, 1, 0)),
    )
    assert window._command_mode == "endpoint_alignment_bar_selection"
    edge_name = "B1" if with_edge_bar else "Aresta 1"
    assert model.plates[plate.name].edge_positioning == ((edge_name, 900.0, 0.0),)
    assert model.plates[plate.name].supports == supports
    assert model.plates[plate.name].contour == plate.contour
    adjusted = model.plates[plate.name]
    mesh, _edges = window.scene._detailed_plate_meshes(adjusted, np.asarray(plate.contour))
    assert mesh.bounds[2] == pytest.approx(-0.9)

    serializer = ProjectSerializer()
    restored = StructuralModel()
    serializer.load_into(restored, serializer.dump(model))
    assert restored.plates[plate.name].edge_positioning == adjusted.edge_positioning

    panel = window.displacement_panel
    panel.configure_for_plate(plate.name)
    assert float(panel._plate_edge_inputs[(edge_name, "YZ")].text()) == 900.0
    panel._plate_edge_inputs[(edge_name, "YZ")].setText("800")
    panel._plate_edge_positioning_changed(edge_name)
    assert model.plates[plate.name].edge_positioning == ((edge_name, 800.0, 0.0),)


def test_subtract_end_routes_from_bar_selection_to_reference_face(window):
    window.start_detail_end_cut()
    assert window._command_mode == "detail_end_cut_target_selection"
    assert window.scene._node_component_pick_through

    click(window, ("bar", "B1"))
    assert window._command_mode == "detail_end_cut_face_selection"
    assert window._detail_end_cut_target == "B1"
    assert window.scene._detail_end_cut_target == "B1"

    window.cancel_member_placement()
    assert window._command_mode is None
    assert window._detail_end_cut_target is None
    assert not window.scene._node_component_pick_through


def test_subtract_end_chooses_the_protruding_side_from_face_position(window, monkeypatch):
    window._command_mode = "detail_end_cut_face_selection"
    window._detail_end_cut_target = "B1"
    monkeypatch.setattr(window, "refresh_scene", lambda **_kwargs: None)

    window._apply_detail_end_cut_face(
        ("plate", "P-reference", 0, (0.7, 0.0, 0.0), (1.0, 0.0, 0.0)),
    )
    assert window.model.bars["B1"].detail_end_cuts == ()
    window._confirm_command_selection()

    cuts = window.model.bars["B1"].detail_end_cuts
    assert len(cuts) == 1
    assert cuts[0].point == pytest.approx((0.7, 0.0, 0.0))
    assert cuts[0].normal == pytest.approx((1.0, 0.0, 0.0))
    assert cuts[0].reference_label == "Placa P-reference"
    assert window._command_mode == "detail_end_cut_target_selection"


def test_subtract_end_uses_intersection_of_ctrl_selected_faces(window, monkeypatch):
    window._command_mode = "detail_end_cut_face_selection"
    window._detail_end_cut_target = "B1"
    monkeypatch.setattr(window, "refresh_scene", lambda **_kwargs: None)

    window._apply_detail_end_cut_face(
        ("plate", "P-x", 0, (0.7, 0.0, 0.0), (1.0, 0.0, 0.0)),
    )
    window._apply_detail_end_cut_face(
        ("plate", "P-y", 1, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
        add_face=True,
    )

    assert window.model.bars["B1"].detail_end_cuts == ()
    window._confirm_command_selection()

    cuts = window.model.bars["B1"].detail_end_cuts
    assert len(cuts) == 1
    assert cuts[0].point == pytest.approx((0.7, 0.0, 0.0))
    assert cuts[0].normal == pytest.approx((1.0, 0.0, 0.0))
    assert "P-x" in cuts[0].reference_label and "P-y" in cuts[0].reference_label
    assert window._command_mode == "detail_end_cut_target_selection"


@pytest.mark.parametrize("preselected", [False, True])
def test_reverse_is_disabled_with_canonical_member_orientation(window, preselected):
    if preselected:
        select(window, ("bar", "B1"), ("bar", "B2"))
    window.start_reverse_member()
    assert window.model.bars["B1"].start_node == "N1"
    assert window.model.bars["B2"].start_node == "N2"
    assert window.model.bars["B3"].start_node == "N3"
    assert window._command_mode is None


@pytest.mark.parametrize("preselected", [False, True])
def test_join_accepts_two_selected_members(window, monkeypatch, preselected):
    if preselected:
        select(window, ("bar", "B1"), ("bar", "B2"))
    window.start_join_members()
    if not preselected:
        ctrl_click(window, monkeypatch, ("bar", "B1"))
        ctrl_click(window, monkeypatch, ("bar", "B2"))
        enter(window)
    assert tuple(window.model.bars) == ("B1", "B3")
    assert (window.model.bars["B1"].start_node, window.model.bars["B1"].end_node) == ("N1", "N3")


@pytest.mark.parametrize("preselected", [False, True])
def test_join_accepts_multiple_members_in_any_selection_order(window, monkeypatch, preselected):
    targets = (("bar", "B2"), ("bar", "B3"), ("bar", "B1"))
    if preselected:
        select(window, *targets)
    window.start_join_members()
    if not preselected:
        for target in targets:
            ctrl_click(window, monkeypatch, target)
        enter(window)
    assert tuple(window.model.bars) == ("B2",)
    assert tuple(window.model.nodes) == ("N1", "N4")
    assert (window.model.bars["B2"].start_node, window.model.bars["B2"].end_node) == ("N1", "N4")


def test_join_rejects_noncollinear_group_without_partial_changes(window, monkeypatch):
    window.model.update_node("N4", 3, 1, 0)
    window.scene.render_model(window.model)
    before = dict(window.model.bars), dict(window.model.nodes), window.model.revision
    window.start_join_members()
    for name in ("B1", "B2", "B3"):
        ctrl_click(window, monkeypatch, ("bar", name))
    enter(window)
    assert (window.model.bars, window.model.nodes, window.model.revision) == before
    assert len(window.model.bars) == 3


@pytest.mark.parametrize("preselected", [False, True])
def test_split_requires_exactly_one_selected_member(window, monkeypatch, preselected):
    opened = []

    def open_member(name):
        opened.append(name)
        monkeypatch.setattr(window.split_member_dialog, "split_configuration", lambda: (name, (0.5, 0.5)))
        window.apply_split_member()

    monkeypatch.setattr(window.split_member_dialog, "open_for_member", open_member)
    if preselected:
        select(window, ("bar", "B1"), ("bar", "B2"))
    window.start_split_member()
    if not preselected:
        ctrl_click(window, monkeypatch, ("bar", "B1"))
        ctrl_click(window, monkeypatch, ("bar", "B2"))
    enter(window)
    assert not opened
    assert len(window.model.bars) == 3
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    enter(window)
    assert opened == ["B1"]
    assert len(window.model.bars) == 4


@pytest.mark.parametrize("preselected", [False, True])
def test_copy_properties_has_one_reference_and_multiple_destinations(window, monkeypatch, preselected):
    window.model.update_member_color("B1", "#0969da")
    monkeypatch.setattr(window.member_property_copy_panel, "selected_properties", lambda: frozenset({"color"}))
    if preselected:
        select(window, ("bar", "B1"), ("bar", "B2"), ("bar", "B3"))
    window.start_copy_member_properties()
    if not preselected:
        click(window, ("bar", "B1"))
        ctrl_click(window, monkeypatch, ("bar", "B2"))
        ctrl_click(window, monkeypatch, ("bar", "B3"))
    enter(window)
    assert {member.color for member in window.model.bars.values()} == {"#0969da"}
    assert window._copy_properties_reference == "B1"
    assert window.selected_elements == []


@pytest.mark.parametrize("target_kind", ["node", "bar"])
@pytest.mark.parametrize("preselected", [False, True])
def test_action_applies_once_to_all_matching_targets(window, monkeypatch, target_kind, preselected):
    names = ("N1", "N2") if target_kind == "node" else ("B1", "B2")
    launch = (target_kind, "global", {"FZ": (-5.0,)})
    dialog = SimpleNamespace(
        exec=lambda: QDialog.DialogCode.Accepted,
        launch_data=lambda: launch,
        rect=lambda: QRect(0, 0, 100, 100), move=lambda *_: None,
    )
    monkeypatch.setattr("osa.ui.main_window.ActionDialog", lambda *_: dialog)
    if preselected:
        select(window, *((target_kind, name) for name in names))
    window.start_load_command()
    if not preselected:
        for name in names:
            ctrl_click(window, monkeypatch, (target_kind, name))
        enter(window)
    actions = tuple(window.model.actions.values())
    assert len(actions) == 2
    assert {action.target for action in actions} == set(names)
    enter(window)
    assert len(window.model.actions) == 2


def test_delete_removes_the_full_selection_members_before_nodes(window):
    select(window, ("node", "N1"), ("bar", "B1"), ("bar", "B2"), ("node", "N2"))
    window.scene.plotter.setFocus()
    window.delete_selected()
    assert tuple(window.model.bars) == ("B3",)
    assert tuple(window.model.nodes) == ("N3", "N4")


def test_scene_hide_and_reveal_accept_ctrl_selection(window, monkeypatch):
    window.model.add_scene_view("Vista")
    window.scene.render_model(window.model)
    window.start_scene_hide_selection()
    ctrl_click(window, monkeypatch, ("bar", "B1"))
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    enter(window)
    assert window.model.scene_views["Vista"] == {"B1", "B2"}
    window.start_scene_reveal_selection()
    ctrl_click(window, monkeypatch, ("bar", "B1"))
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    enter(window)
    assert window.model.scene_views["Vista"] == {"B2"}
    window.show_all_scene_members()
    assert window.model.scene_views["Vista"] == set()


def test_group_command_accepts_ctrl_multiselection_and_groups_bars(window, monkeypatch):
    # "Verificação" is the visible palette label; the internal group is Memorial.
    window.palette.show_group("Memorial")
    window.handle_command("GROUP")
    assert window._command_mode == "verification_group_selection"

    ctrl_click(window, monkeypatch, ("bar", "B1"))
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    assert window.selected_elements == [("bar", "B1"), ("bar", "B2")]

    enter(window)
    group = window.model.verification_group_for("B1")
    assert group is not None
    assert group["members"] == ("B1", "B2")
    assert window.model.verification_group_for("B2") is group
    assert window._command_mode is None

    ctrl_click(window, monkeypatch, ("bar", "B1"))
    assert window.selected_elements == [("bar", "B1"), ("bar", "B2")]
    ctrl_click(window, monkeypatch, ("bar", "B2"))
    assert window.selected_elements == []


def test_escape_cancels_pending_multi_selection_without_model_changes(window, monkeypatch):
    revision = window.model.revision
    for start in (
        window.start_copy_elements, window.start_reverse_member,
        window.start_join_members, window.start_split_member,
        window.start_copy_member_properties,
        window.start_group_verification_elements,
    ):
        window.clear_selection()
        start()
        ctrl_click(window, monkeypatch, ("bar", "B1"))
        ctrl_click(window, monkeypatch, ("bar", "B2"))
        window.cancel_member_placement()
        assert window._command_mode is None
        assert window.model.revision == revision
        assert len(window.model.bars) == 3


def test_move_selection_reference_destination_and_escape(window, monkeypatch):
    monkeypatch.setattr(window, 'refresh_scene', lambda **kwargs: None)
    select(window, ('bar', 'B1'), ('node', 'N2'))
    window.start_move_elements()
    window._confirm_copy_elements()
    assert window._command_mode == 'move_elements_reference_placement'
    window._handle_copy_placement_point((0, 0, 0))
    window._handle_copy_placement_point((0, 1, 0))
    assert window.model.nodes['N1'].y == 1
    assert window.model.nodes['N2'].y == 1
    assert window.model.nodes['N3'].y == 0
    assert window._command_mode is None
    assert not window.scene._member_placement_mode
    window.start_move_elements()
    window.cancel_member_placement()
    assert window._command_mode is None
    assert not window.selected_elements


@pytest.mark.parametrize('kind', ['node', 'plate'])
def test_property_copy_switch_uses_matching_reference_and_destinations(window, kind):
    if kind == 'node':
        source, target = 'N1', 'N2'
        window.model.update_node_supports(source, (True,) * 6)
    else:
        source = window.model.add_plate(((0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0)), thickness_mm=180).name
        target = window.model.add_plate(((3, 0, 0), (5, 0, 0), (5, 2, 0), (3, 2, 0))).name
    window.start_copy_member_properties()
    window.member_property_copy_panel.kind_switch._buttons[kind].click()
    assert window._copy_properties_reference is None
    select(window, (kind, source))
    window._confirm_command_selection()
    assert window._copy_properties_reference == source
    select(window, (kind, target))
    window._confirm_command_selection()
    if kind == 'node':
        assert window.model.nodes[target].supports == (True,) * 6
    else:
        assert window.model.plates[target].thickness_mm == 180
    window.cancel_member_placement()


def test_property_copy_panel_resizes_immediately_when_switching_kinds(window, qt_app):
    window.start_copy_member_properties()
    panel = window.member_property_copy_panel
    heights = {}
    for kind in ('bar', 'node', 'plate', 'bar', 'node', 'plate'):
        panel.kind_switch._buttons[kind].click()
        if kind in heights:
            assert panel.height() == heights[kind]
        heights[kind] = panel.height()
        assert all(panel.rect().contains(box.geometry()) for box in panel.checkboxes.values())
        qt_app.processEvents()
        assert panel.height() == heights[kind]
    assert heights['node'] < heights['plate'] < heights['bar']
    window.cancel_member_placement()


def test_action_launcher_applies_pressure_to_multiple_plates(window, monkeypatch):
    from types import SimpleNamespace
    plates = [window.model.add_plate(((x, 0, 0), (x+2, 0, 0), (x+2, 2, 0), (x, 2, 0))) for x in (0, 3)]
    monkeypatch.setattr('osa.ui.main_window.ActionDialog', lambda *_: SimpleNamespace(
        move=lambda *_: None, rect=lambda: QRect(),
        exec=lambda: QDialog.DialogCode.Accepted,
        launch_data=lambda: ('plate', 'local', {'PX': (-2., -4.), 'PY': (-1.,)}),
    ))
    window.start_load_command()
    select(window, *(('plate', plate.name) for plate in plates))
    window._confirm_command_selection()
    actions = [action for action in window.model.actions.values() if action.kind == 'plate_surface_pressure']
    assert {action.target for action in actions} == {plate.name for plate in plates}
    assert all(action.components == (-2., -4., -1., -1.) for action in actions)
    window.cancel_member_placement()


def test_component_toggle_hides_geometry_and_survives_scene_refresh(window):
    from osa.domain.entities import NodeComponentAssignment
    window.palette.show_group('Geometria')
    window.model.update_node_component('N1', NodeComponentAssignment('base_plate', ()))
    window.scene.render_model(window.model)
    scene = window.scene
    assert scene._node_component_actors
    assignment = window.model.nodes['N1'].component
    revision = window.model.revision
    action = next(action for action in window.top_icon_palette.geometry_options_menu.actions() if action.text() == 'Componente')
    assert action.isChecked()
    action.defaultWidget().click()
    assert not action.isChecked()
    assert not scene._node_component_actors
    assert not scene._node_component_pick_actors
    scene.render_model(window.model)
    assert not scene._node_component_actors
    action.defaultWidget().click()
    assert action.isChecked()
    assert scene._node_component_actors
    assert window.model.nodes['N1'].component == assignment
    assert window.model.revision == revision


@pytest.mark.parametrize('other_section', ['Geometria', 'Ações', 'Análise', 'Memorial'])
def test_detailing_shows_components_and_restores_hidden_preference(window, other_section):
    from osa.domain.entities import NodeComponentAssignment
    window.palette.show_group('Geometria')
    window.model.update_node_component('N1', NodeComponentAssignment('base_plate', ()))
    window.scene.render_model(window.model)
    button = window.top_icon_palette._visibility_buttons['components']
    button.setChecked(False)
    assert not window.scene._node_component_actors
    window.palette.show_group('Detalhamento')
    assert window.scene._node_component_actors
    assert not button.isChecked()
    window.scene.render_model(window.model)
    assert window.scene._node_component_actors
    window.palette.show_group(other_section)
    assert not window.scene._node_component_actors
    assert not button.isChecked()
    button.setChecked(True)
