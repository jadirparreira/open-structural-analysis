import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QLabel

from osa.model import StructuralModel
from osa.persistence.project_repository import ProjectRepository
from osa.ui.main_window import MainWindow


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window._plate_closure_mode = 'perguntar'
    window.plate_placement_editor.placement_mode_switch.set_selection('bars')
    window.show()
    window.show_editor()
    for name, x, y in [('N1', 0, 0), ('N2', 4, 0), ('N3', 4, 3), ('N4', 0, 3)]:
        window.model.add_node(name, x, y, 0)
    window.model.add_bar('B1', 'N1', 'N2')
    window.model.add_bar('B2', 'N2', 'N3')
    window.model.add_bar('B3', 'N3', 'N4')
    window.model.add_rigid_bar('N4', 'N1')
    window.scene.render_model(window.model)
    yield window
    window.scene.plotter.close()
    window.hide()
    window.deleteLater()
    app.processEvents()


def click(window, kind, name):
    window.scene.element_clicked.emit(kind, name, window.scene.element_center(kind, name))


def plate_connection_selectors(window):
    from osa.ui.selector import SelectorComboBox

    return {
        field.accessibleName(): field
        for root in window.properties._context_widgets
        for field in ([root] if isinstance(root, SelectorComboBox) else root.findChildren(SelectorComboBox))
    }


def test_geometry_visibility_commands_hide_and_reveal_plates(window):
    plate = window.model.add_plate(((0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)))
    window.model.add_scene_view("Sem laje")
    window.top_icon_palette.reload_scene_views()
    window.scene.render_model(window.model)
    window.start_scene_hide_selection()
    window.scene.selection_changed.emit((("plate", plate.name),))
    assert window.selected_elements == [("plate", plate.name)]
    window._confirm_scene_view_selection()
    assert window.model.scene_view_hidden_plates["Sem laje"] == {plate.name}
    assert not window.scene._plate_actors[plate.name].GetVisibility()
    window.start_scene_reveal_selection()
    assert window.scene._plate_actors[plate.name].GetVisibility()
    window.scene.selection_changed.emit((("plate", plate.name),))
    window._confirm_scene_view_selection()
    assert not window.model.scene_view_hidden_plates["Sem laje"]
    assert window.scene._plate_actors[plate.name].GetVisibility()


def test_closed_contour_create_inspect_save_delete(window, tmp_path):
    window.start_plate_placement()
    for name in ('B1', 'B2', 'B3'):
        click(window, 'bar', name)
    assert window.scene._selected_elements == (('bar', 'B1'), ('bar', 'B2'), ('bar', 'B3'))
    click(window, 'rigid_bar', 'N4-N1')
    assert list(window.model.plates) == ['P1']
    assert 'P1' in window.scene._plate_actors
    click(window, 'plate', 'P1')
    assert window.properties.title.text() == 'Placa'
    assert window.properties.identity_value.text() == 'P1'
    path = tmp_path / 'plate.osa'
    ProjectRepository().save(window.model, path)
    restored = StructuralModel()
    ProjectRepository().load(restored, path)
    assert restored.plates == window.model.plates
    window.delete_selected()
    assert not window.model.plates


def test_plate_mode_switch_preserves_edges_selection_and_preview(window):
    switch = window.plate_placement_editor.placement_mode_switch
    window.scene._snap_types['endpoint'] = False
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    switch._buttons['exact'].click()
    window._handle_member_placement_point((4, 0, 0))
    window._handle_member_placement_point((4, 3, 0))
    edges = list(window._plate_manual_segments)
    vertices = list(window._plate_point_vertices)

    for _ in range(2):
        switch._buttons['bars'].click()
        assert not window.scene._snap_types['endpoint']
        assert window.scene._selected_elements == (('bar', 'B1'),)
        switch._buttons['exact'].click()
        assert window.scene._snap_types['endpoint']
        assert window._plate_manual_segments == edges
        assert window._plate_point_vertices == vertices
        assert window._plate_selection == [('bar', 'B1')]
        assert window.scene._selected_elements == (('bar', 'B1'),)
        assert len(window.scene._plate_manual_actors) == len(edges)
        assert tuple(window.scene._member_preview_start) == vertices[-1]

    window._handle_member_placement_point((0, 3, 0))
    window._confirm_command_selection()
    assert set(window.model.plates['P1'].contour) == {
        (0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0),
    }
    assert ('bar', 'B1') in window.model.plates['P1'].supports
    assert not window.scene._snap_types['endpoint']


@pytest.mark.parametrize('finish', ['bar', 'automatic', 'exact'])
def test_plate_mixed_contour_survives_switches_and_closes(window, finish):
    switch = window.plate_placement_editor.placement_mode_switch
    switch._buttons['exact'].click()
    window.start_plate_placement()
    window._handle_member_placement_point((0, 0, 0))
    window._handle_member_placement_point((4, 0, 0))
    switch._buttons['bars'].click()
    click(window, 'bar', 'B1')  # An existing coordinate edge must not be duplicated.
    assert window._plate_selection == []
    click(window, 'bar', 'B2')
    switch._buttons['exact'].click()
    window._handle_member_placement_point((4, 3, 0))
    window._handle_member_placement_point((0, 3, 0))
    if finish == 'exact':
        window._confirm_command_selection()
    else:
        switch._buttons['bars'].click()
        if finish == 'bar':
            click(window, 'rigid_bar', 'N4-N1')
        else:
            window._plate_closure_mode = 'automatico'
            window._confirm_command_selection()
    plate = window.model.plates['P1']
    assert set(plate.contour) == {(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)}
    assert ('bar', 'B2') in plate.supports
    assert window._command_mode is None


def test_cancel_mixed_plate_clears_draft_before_next_placement(window):
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    window.plate_placement_editor.placement_mode_switch._buttons['exact'].click()
    window._handle_member_placement_point((4, 0, 0))
    window._handle_member_placement_point((4, 3, 0))
    window.cancel_member_placement()
    window.start_plate_placement()
    assert window._plate_selection == []
    assert window._plate_segments == []
    assert window._plate_manual_segments == []
    assert window._plate_point_vertices == []
    assert not window.model.plates


@pytest.mark.parametrize('finish', ['enter', 'first_vertex'])
def test_exact_plate_closes_after_switching_without_selecting_bars(window, finish):
    switch = window.plate_placement_editor.placement_mode_switch
    switch._buttons['exact'].click()
    window.start_plate_placement()
    for point in ((0, 0, 0), (4, 0, 0), (4, 3, 0)):
        window._handle_member_placement_point(point)
    switch._buttons['bars'].click()
    switch._buttons['exact'].click()
    if finish == 'enter':
        window._confirm_command_selection()
    else:
        window._handle_member_placement_point((0, 0, 0))
    assert set(window.model.plates['P1'].contour) == {(0, 0, 0), (4, 0, 0), (4, 3, 0)}


@pytest.mark.parametrize('start_with_points', [False, True])
def test_mixed_plate_closes_on_last_exact_edge_without_enter(window, start_with_points):
    switch = window.plate_placement_editor.placement_mode_switch
    window.scene._snap_types['endpoint'] = False
    switch._buttons['exact' if start_with_points else 'bars'].click()
    window.start_plate_placement()
    if start_with_points:
        window._handle_member_placement_point((0, 0, 0))
        window._handle_member_placement_point((4, 0, 0))
        switch._buttons['bars'].click()
        click(window, 'bar', 'B2')
    else:
        click(window, 'bar', 'B1')
        click(window, 'bar', 'B2')
    switch._buttons['exact'].click()
    window._handle_member_placement_point((4, 3, 0))
    window._handle_member_placement_point((0, 3, 0))
    assert not window.model.plates
    assert window._command_mode == 'plate_point_placement'
    window._handle_member_placement_point((0, 0, 0))

    plate = window.model.plates['P1']
    assert set(plate.contour) == {(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)}
    assert ('bar', 'B2') in plate.supports
    assert window._command_mode is None
    assert not window.plate_placement_editor.isVisible()
    assert not window.scene._plate_manual_actors
    assert window.scene._member_preview_start is None
    assert not window.scene._snap_types['endpoint']


def test_mixed_plate_closes_with_only_two_exact_points(window):
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    click(window, 'bar', 'B2')
    window.plate_placement_editor.placement_mode_switch._buttons['exact'].click()
    window._handle_member_placement_point((4, 3, 0))
    assert not window.model.plates
    window._handle_member_placement_point((0, 0, 0))
    assert set(window.model.plates['P1'].contour) == {(0, 0, 0), (4, 0, 0), (4, 3, 0)}
    assert window._command_mode is None


def test_plate_connections_use_standard_selectors_and_hide_edges_without_bars(window):
    from osa.ui.selector import SelectorComboBox

    window.model.remove_rigid_bar('N4-N1')
    window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    window.scene.render_model(window.model)
    window.properties.show_for('plate', 'P1', 'Geometria')
    selectors = {field.accessibleName(): field for field in window.properties.findChildren(SelectorComboBox)}
    edges = selectors['Aresta da placa']
    connection = selectors['Vinculação da aresta da placa']
    assert edges.count() == 3
    assert [connection.itemText(index) for index in range(3)] == ['Livre', 'Articulado', 'Engastado']
    assert connection.currentData() == 'supported'
    edge = edges.currentData()
    connection.setCurrentIndex(connection.findData('free'))
    assert dict(window.model.plates['P1'].edge_connections)[edge] == 'free'
    window.properties.show_for('plate', 'P1', 'Geometria')
    connection = plate_connection_selectors(window)['Vinculação da aresta da placa']
    assert connection.currentData() == 'free'


def test_plate_connection_symbols_follow_the_common_visibility_toggle_and_refresh(window):
    plate = window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    scene = window.scene
    scene.render_model(window.model)
    assert scene._plate_connection_actors[plate.name].GetVisibility()
    scene.set_member_releases_visible(False)
    assert not scene._plate_connection_actors[plate.name].GetVisibility()
    scene.set_member_releases_visible(True)
    assert scene._plate_connection_actors[plate.name].GetVisibility()
    scene.set_solid_members_visible(True)
    assert scene._plate_connection_actors[plate.name].GetVisibility()
    window.model.update_plate(plate.name, edge_connections=tuple((edge, 'free') for edge in range(4)))
    scene.update_plate_rendering(plate.name)
    assert plate.name not in scene._plate_connection_actors


def test_mcp_plate_connection_edit_updates_the_selected_panel_and_symbols(window):
    window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    window.refresh_scene()
    click(window, 'plate', 'P1')
    before = window.scene._plate_connection_actors['P1'].GetMapper().GetInput().GetNumberOfLines()
    window._mcp_dispatcher.resume()
    window._mcp_application.update_plate_properties(
        'P1', edge_connections=[{'edge_index': 0, 'state': 'fixed'}],
    )
    QApplication.processEvents()
    connection = plate_connection_selectors(window)['Vinculação da aresta da placa']
    assert connection.currentData() == 'fixed'
    after = window.scene._plate_connection_actors['P1'].GetMapper().GetInput().GetNumberOfLines()
    assert after < before


def test_automatic_and_manual_closure(window, monkeypatch):
    import osa.ui.main_window as module
    class Auto:
        choice = 'automatic'
        def __init__(self, *args): pass
        def move(self, *args): pass
        def rect(self): return window.rect()
        def exec(self): return 1
    monkeypatch.setattr(module, 'PlateClosureDialog', Auto)
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    click(window, 'bar', 'B2')
    click(window, 'bar', 'B3')
    window._confirm_command_selection()
    assert list(window.model.plates) == ['P1']
    Auto.choice = 'manual'
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    click(window, 'bar', 'B2')
    click(window, 'bar', 'B3')
    window._confirm_command_selection()
    assert window._command_mode == 'plate_manual'
    window._handle_member_placement_point((0, 0, 0))
    window._handle_member_placement_point((0, 3, 0))
    assert list(window.model.plates) == ['P1', 'P2']
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    window.cancel_member_placement()
    assert window._command_mode is None
    assert len(window.model.plates) == 2


def test_plate_picking_and_bar_highlight_with_solid_toggle(window):
    import numpy as np
    window.start_plate_placement()
    for name in ('B1', 'B2', 'B3'):
        click(window, 'bar', name)
    click(window, 'rigid_bar', 'N4-N1')
    scene = window.scene
    scene.plotter.view_xy()
    scene.reset_camera()
    scene.plotter.render()
    scene.plotter.render_window.SetSize(scene.plotter.width(), scene.plotter.height())
    screen, visible = scene._world_to_screen(np.array([2.0, 1.5, 0.0]))
    assert visible
    scene._pointer_position = tuple(screen)
    interactor = scene.plotter.iren.interactor
    height = scene.plotter.render_window.GetSize()[1]
    interactor.SetEventInformation(int(screen[0]), int(height - screen[1]), 0, 0, 'a', 0, None)
    assert scene._pick() == ('plate', 'P1')
    for solid in (False, True):
        scene.set_solid_members_visible(solid)
        window.start_plate_placement()
        click(window, 'bar', 'B1')
        click(window, 'rigid_bar', 'N4-N1')
        assert scene._selected_elements == (('bar', 'B1'), ('rigid_bar', 'N4-N1'))
        window.cancel_member_placement()


@pytest.mark.parametrize('solid', [False, True])
def test_pick_real_bar_for_plate_in_both_representations(window, solid):
    import numpy as np
    model, scene = window.model, window.scene
    model.update_bar_section('B1', 'Barra Retangular')
    model.update_member_profile('B1', 'R1', {'b': 200, 'h': 200})
    scene.render_model(model)
    scene.set_solid_members_visible(solid)
    scene.plotter.view_xy()
    scene.reset_camera()
    scene.plotter.render()
    scene.plotter.render_window.SetSize(scene.plotter.width(), scene.plotter.height())
    window.start_plate_placement()
    world = np.array([2., 0., 0.1 if solid else 0.])
    screen, visible = scene._world_to_screen(world)
    assert visible
    scene._pointer_position = tuple(screen)
    height = scene.plotter.render_window.GetSize()[1]
    scene.plotter.iren.interactor.SetEventInformation(
        int(screen[0]), int(height - screen[1]), 0, 0, 'a', 0, None,
    )
    picked = scene._pick()
    assert picked == ('bar', 'B1')
    scene.element_clicked.emit(*picked, scene.element_center(*picked))
    assert scene._selected_elements == (('bar', 'B1'),)
    assert 'selected:bar' in scene._highlight_actors


def test_manual_closing_restores_snap_and_rejects_invalid_segment(window, monkeypatch):
    import osa.ui.main_window as module
    class Manual:
        choice = 'manual'
        def __init__(self, *args): pass
        def move(self, *args): pass
        def rect(self): return window.rect()
        def exec(self): return 1
    monkeypatch.setattr(module, 'PlateClosureDialog', Manual)
    window.scene._snap_types['endpoint'] = False
    window.start_plate_placement()
    click(window, 'bar', 'B1')
    window._confirm_command_selection()
    assert window.scene._snap_types['endpoint']
    window._plate_manual_point((0, 0, 0))
    window._plate_manual_point((4, 0, 0))
    assert not window.model.plates
    assert window._plate_manual_segments == []
    window.cancel_member_placement()
    assert not window.scene._snap_types['endpoint']
    assert not window.scene._placement_active()


def test_plate_panel_properties_and_solid_thickness_roundtrip(window, tmp_path):
    from PySide6.QtWidgets import QComboBox, QLineEdit
    window.start_plate_placement()
    for name in ('B1', 'B2', 'B3'):
        click(window, 'bar', name)
    click(window, 'rigid_bar', 'N4-N1')
    plate = window.model.plates['P1']
    window.model.update_plate(plate.name, material='Concreto C30', thickness_mm=100)
    assert plate.color == window.model.bars['B1'].color == '#6e7781'
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == pytest.approx(.7)
    assert window.scene._plate_antialiasing._active
    assert plate.supports == (('bar', 'B1'), ('bar', 'B2'), ('bar', 'B3'), ('rigid_bar', 'N4-N1'))
    click(window, 'plate', 'P1')
    panel = window.properties
    assert panel.member_color_button.isVisible()
    related_bars = next(
        label for label in panel.findChildren(QLabel)
        if label.accessibleName() == 'Barras e placas relacionadas'
    )
    assert related_bars.text() == 'B1, B2, B3, N4-N1'
    material = next(
        field for field in panel.findChildren(QComboBox)
        if field.accessibleName() == 'Material da placa'
    )
    assert material.currentText() == 'Concreto C30'
    window.toggle_plate_section_panel(panel._plate_section_settings_button)
    thickness = window.plate_section_panel.thickness
    assert thickness.value() == 100
    thickness.setValue(240)
    thickness.editingFinished.emit()
    panel._toggle_color_palette()
    assert panel._color_palette.isVisible()
    panel._color_selected('#ff0000')
    assert window.model.plates['P1'].thickness_mm == 240
    assert window.model.plates['P1'].color == '#ff0000'
    window.scene.set_solid_members_visible(True)
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == pytest.approx(1.0)
    assert not window.scene._plate_antialiasing._active
    surface = window.scene._plate_actors['P1'].GetMapper().GetInput()
    assert surface.GetBounds()[5] - surface.GetBounds()[4] == pytest.approx(.24)
    window.scene.plotter.view_xy()
    window.scene.reset_camera()
    window.scene.plotter.render_window.SetSize(window.scene.plotter.width(), window.scene.plotter.height())
    screen, visible = window.scene._world_to_screen(np.array([2., 1.5, .12]))
    assert visible
    window.scene._pointer_position = tuple(screen)
    height = window.scene.plotter.render_window.GetSize()[1]
    window.scene.plotter.iren.interactor.SetEventInformation(
        int(screen[0]), int(height - screen[1]), 0, 0, 'a', 0, None,
    )
    assert window.scene._pick() == ('plate', 'P1')
    outline = window.scene._plate_edge_actors['P1'].GetMapper().GetInput()
    assert outline.GetNumberOfLines() == 6  # two perimeter loops, four vertical edges
    assert outline.GetNumberOfVerts() == 0
    window.scene.set_solid_members_visible(False)
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == pytest.approx(.7)
    assert window.scene._plate_antialiasing._active
    window.scene.set_antialiasing_samples(0)
    assert window.scene._plate_antialiasing._active
    window.scene.set_antialiasing_samples(4)
    assert window.scene._plate_antialiasing._active
    assert window.scene._plate_edge_actors['P1'].GetProperty().GetOpacity() == pytest.approx(1.0)
    outline = window.scene._plate_edge_actors['P1'].GetMapper().GetInput()
    assert outline.GetNumberOfLines() == 1
    assert outline.GetNumberOfPoints() == 4
    path = tmp_path / 'with-properties.osa'
    ProjectRepository().save(window.model, path)
    restored = StructuralModel()
    ProjectRepository().load(restored, path)
    assert restored.plates['P1'] == window.model.plates['P1']
    restored.remove_bar('B1')
    assert ('bar', 'B1') not in restored.plates['P1'].supports


def test_plate_action_and_analysis_panels_show_only_the_requested_fields(window):
    from PySide6.QtWidgets import QLabel, QLineEdit

    window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    window.scene.render_model(window.model)
    window.selected_action_name = 'Caso'
    window.action_service.add_plate_surface_pressure('P1', -3.0, 'Caso')

    panel = window.properties
    panel.show_for('plate', 'P1', 'Ações')
    assert panel.name.text() == 'Identidade'
    assert panel.identity_value.text() == 'P1'
    assert not panel.member_color_button.isVisible()
    assert panel.findChild(QLabel, 'propertySection').text() == 'Identidade'
    labels = [label.text() for label in panel.findChildren(QLabel)]
    assert 'Ação na superfície' in labels
    assert 'Barras' not in labels and 'Material' not in labels and 'Espessura' not in labels
    pressure_field = next(
        field for field in panel.findChildren(QLineEdit)
        if field.accessibleName() == 'Pressão variável em X local (kN/m²)'
    )
    assert pressure_field.text() == '-3'
    assert all(field.accessibleName() != 'Espessura da placa (mm)'
               for field in panel.findChildren(QLineEdit))
    assert panel._format_plate_pressure(1.23456) == '1.235'
    assert panel._format_plate_pressure(1.2) == '1.2'
    assert panel._format_plate_pressure(1.0) == '1'

    panel.show_for('plate', 'P1', 'Análise')
    QApplication.processEvents()
    labels = [label.text() for label in panel.findChildren(QLabel) if label.isVisible()]
    assert panel.identity_value.text() == 'P1'
    assert not panel.member_color_button.isVisible()
    assert labels == ['Placa', 'Identidade']


def test_old_plate_recovers_matching_supports(window):
    from osa.persistence.project_serializer import ProjectSerializer
    window.start_plate_placement()
    for name in ('B1', 'B2', 'B3'):
        click(window, 'bar', name)
    click(window, 'rigid_bar', 'N4-N1')
    serializer = ProjectSerializer()
    data = serializer.dump(window.model)
    for field in ('supports', 'color', 'thickness_mm'):
        del data['plates'][0][field]
    restored = StructuralModel()
    serializer.load_into(restored, data)
    assert set(restored.plates['P1'].supports) == {('bar', 'B1'), ('bar', 'B2'), ('bar', 'B3'), ('rigid_bar', 'N4-N1')}


def test_dashed_intersections_follow_solid_mode_and_geometry(window):
    model, scene = window.model, window.scene
    scene.set_face_intersection_edges_enabled(True)
    model.add_plate(((-2, -2, 0), (6, -2, 0), (6, 5, 0), (-2, 5, 0)))
    model.update_bar_section('B1', 'Barra Retangular')
    model.update_member_profile('B1', 'R1', {'b': 300, 'h': 300})
    scene.render_model(model)
    assert scene._plate_intersection_actor is None
    scene.set_solid_members_visible(True)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    assert scene._plate_intersection_actor is not None
    assert scene._plate_intersection_actor.GetMapper().GetInput().GetNumberOfLines() > 0
    assert scene._plate_intersection_actor.GetProperty().GetOpacity() == 1
    scene.set_solid_members_visible(False)
    assert not scene._plate_intersection_actor.GetVisibility()
    scene.set_solid_members_visible(True)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    model.update_node('N1', 0, 0, 5)
    model.update_node('N2', 4, 0, 5)
    scene.refresh_model_changes(model)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    assert scene._plate_intersection_actor is None


def test_bar_intersections_without_plate_are_solid_only(window):
    model, scene = window.model, window.scene
    scene.set_face_intersection_edges_enabled(True)
    for name in ('B1', 'B2'):
        model.update_bar_section(name, 'Barra Retangular')
        model.update_member_profile(name, name, {'b': 300, 'h': 300})
    scene.render_model(model)
    assert not model.plates
    scene.set_solid_members_visible(True)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    assert scene._plate_intersection_actor is not None
    assert scene._plate_intersection_actor.GetMapper().GetInput().GetNumberOfLines() > 0
    scene.set_solid_members_visible(False)
    assert not scene._plate_intersection_actor.GetVisibility()


def test_bar_hover_and_selection_color_only_associated_intersections(window):
    import pyvista as pv
    model, scene = window.model, window.scene
    scene.set_face_intersection_edges_enabled(True)
    model.add_plate(((-2, -2, 0), (6, -2, 0), (6, 5, 0), (-2, 5, 0)))
    for name in ('B1', 'B2'):
        model.update_bar_section(name, 'Barra Retangular')
        model.update_member_profile(name, name, {'b': 300, 'h': 300})
    scene.render_model(model)
    scene.set_solid_members_visible(True)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    mesh = pv.wrap(scene._plate_intersection_actor.GetMapper().GetInput())
    assert not scene._plate_intersection_actor.GetMapper().GetScalarVisibility()
    a, b = mesh.cell_data['member_a'], mesh.cell_data['member_b']
    names = scene._plate_intersection_names
    i, j = names.index('B1'), names.index('B2')
    b1 = (a == i) | (b == i)
    b2 = (a == j) | (b == j)
    assert np.any(b1 & b2)  # both members own their shared intersection
    assert np.any(b1 & ~b2) and np.any(b2 & ~b1)  # plate intersections remain separate
    plate_ids = np.asarray(mesh.cell_data['plate'])
    plate = plate_ids == 0
    original_face = scene._plate_actors['P1'].GetProperty().GetColor()
    scene._hovered = ('bar', 'B1')
    scene._sync_highlights()
    hover = scene._plate_intersection_overlays['hover']
    assert hover.GetVisibility()
    assert not hover.GetMapper().GetScalarVisibility()
    assert hover.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(b1))
    assert hover.GetProperty().GetColor() == pytest.approx((36/255, 41/255, 47/255))
    scene.set_selection_highlight((('bar', 'B2'),))
    selected = scene._plate_intersection_overlays['selected']
    assert selected.GetVisibility()
    assert selected.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(b2))
    assert selected.GetProperty().GetColor() == pytest.approx((9/255, 105/255, 218/255))
    assert hover.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(b1 & ~b2))
    scene._hovered = ('plate', 'P1')
    scene.set_selection_highlight(())
    assert hover.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(plate))
    assert scene._plate_actors['P1'].GetProperty().GetColor() == pytest.approx(original_face)
    assert scene._plate_edge_actors['P1'].GetProperty().GetColor() == pytest.approx((36/255, 41/255, 47/255))
    scene.set_selection_highlight((('plate', 'P1'),))
    assert selected.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(plate))
    assert scene._plate_actors['P1'].GetProperty().GetColor() == pytest.approx(original_face)
    assert scene._plate_edge_actors['P1'].GetProperty().GetColor() == pytest.approx((9/255, 105/255, 218/255))
    scene._hovered = None
    scene.set_selection_highlight(())
    assert not selected.GetVisibility()
    assert not hover.GetVisibility()
    assert scene._plate_intersection_actor.GetVisibility()
    assert scene._plate_intersection_actor.GetMapper().GetInput().GetNumberOfLines() == mesh.n_lines
    assert scene._plate_intersection_actor.GetProperty().GetColor() == pytest.approx((69/255, 75/255, 82/255))
    assert scene._plate_actors['P1'].GetProperty().GetColor() == pytest.approx(original_face)


def test_deformation_hides_original_plate_mesh_during_hover(window):
    from osa.domain import AnalysisResult

    model, scene = window.model, window.scene
    model.add_plate(((-2, -2, 0), (6, -2, 0), (6, 5, 0), (-2, 5, 0)))
    for name in ('B1', 'B2'):
        model.update_bar_section(name, 'Barra Retangular')
        model.update_member_profile(name, name, {'b': 300, 'h': 300})
    scene.render_model(model)
    scene.set_solid_members_visible(False)
    assert scene._plate_fe_mesh_actors['P1'].GetVisibility()

    nodes = {
        'FE::N1': {'coordinates': (-2, -2, 0), 'DZ': 0.0},
        'FE::N2': {'coordinates': (6, -2, 0), 'DZ': -0.01},
        'FE::N3': {'coordinates': (6, 5, 0), 'DZ': -0.01},
        'FE::N4': {'coordinates': (-2, 5, 0), 'DZ': 0.0},
    }
    model.analysis_results = [AnalysisResult(
        model.revision, 'Result', plate_results={
            'P1': {'nodes': nodes, 'elements': {'Q1': {'nodes': tuple(nodes)}}},
        },
    )]
    scene._hovered = ('plate', 'P1')
    scene._sync_highlights()
    scene.set_analysis_result_kind('plate')
    scene.set_analysis_result('Result', 'Deformação XYZ')
    scene.set_analysis_visible(True)

    assert not scene._plate_actors['P1'].GetVisibility()
    assert not scene._plate_fe_mesh_actors['P1'].GetVisibility()
    scene._sync_highlights()
    assert not scene._plate_fe_mesh_actors['P1'].GetVisibility()

    scene.set_analysis_visible(False)
    assert scene._plate_fe_mesh_actors['P1'].GetVisibility()


def test_node_markers_follow_deformation_scale_and_return_to_original_position(window):
    from osa.domain import AnalysisResult

    model, scene = window.model, window.scene
    node_index = scene._node_batch.names.index('N2')
    original = np.asarray(scene._node_glyph_points.points[node_index]).copy()
    model.analysis_results = [AnalysisResult(
        model.revision, 'Result', node_results={
            'N2': {'DX': 0.01, 'DY': -0.02, 'DZ': 0.03},
        },
    )]
    scene._hovered = ('node', 'N2')
    scene._sync_highlights()

    scene.set_analysis_deformation_scale(10)
    scene.set_analysis_result('Result', 'Deformação XYZ')
    scene.set_analysis_visible(True)
    assert scene._node_glyph_points.points[node_index] == pytest.approx(
        original + np.asarray((0.01, -0.02, 0.03)) * 10,
    )

    scene.set_analysis_deformation_scale(20)
    assert scene._node_glyph_points.points[node_index] == pytest.approx(
        original + np.asarray((0.01, -0.02, 0.03)) * 20,
    )

    scene.set_analysis_visible(False)
    assert scene._node_glyph_points.points[node_index] == pytest.approx(original)


def test_analysis_palette_switch_selects_diagram_family_and_remembers_each_selection(window):
    palette = window.analysis_top_palette
    assert palette.result_diagrams_button.isChecked()
    assert not palette.plate_diagrams_button.isChecked()
    palette.diagram_selector.setCurrentText('Cortante Y (Vy)')
    assert window.selected_analysis_diagram == 'Cortante Y'
    assert not window.scene.analysis_view_state()['plate_diagrams_visible']

    palette.plate_diagrams_button.click()
    labels = [palette.diagram_selector.itemText(i) for i in range(palette.diagram_selector.count())]
    assert 'Cortante Y (Qy)' in labels
    assert 'Tensão normal Y (σy)' in labels
    assert 'Tensão de cisalhamento XY (τxy)' in labels
    assert 'Cortante Y (Vy)' not in labels
    assert not palette.result_diagrams_button.isChecked()
    assert window.scene.analysis_view_state()['result_kind'] == 'plate'
    assert not window.scene.analysis_view_state()['result_diagrams_visible']
    palette.diagram_selector.setCurrentText('Tensão normal Y (σy)')
    assert window.selected_analysis_diagram == 'Tensão normal Y (σy)'
    assert not palette.deformation_scale_button.isEnabled()

    palette.result_diagrams_button.click()
    assert palette.diagram_selector.currentText() == 'Cortante Y (Vy)'
    assert palette.deformation_scale_button.isEnabled()
    palette.plate_diagrams_button.click()
    assert palette.diagram_selector.currentText() == 'Tensão normal Y (σy)'


def test_plate_diagram_toggle_shows_and_hides_colored_plate_results(window):
    from osa.domain import AnalysisResult

    model, scene = window.model, window.scene
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    scene.render_model(model)
    nodes = {
        'FE::1': {'coordinates': (0, 0, 0)},
        'FE::2': {'coordinates': (4, 0, 0)},
        'FE::3': {'coordinates': (4, 3, 0)},
        'FE::4': {'coordinates': (0, 3, 0)},
    }
    model.analysis_results = [AnalysisResult(model.revision, 'Result', plate_results={
        'P1': {'nodes': nodes, 'elements': {
            'Q1': {'nodes': tuple(nodes), 'moment': [1.0, -2.0, 0.5]},
        }},
    })]

    scene.set_analysis_result_kind('plate')
    scene.set_analysis_result('Result', 'Fletor X (Mx)')
    scene.set_analysis_visible(True)
    assert len(scene._plate_result_actors) == 2
    scale = scene._result_color_scale_widget
    assert not scale.isHidden()
    assert scale.size().width() == 120
    assert scale.size().height() == 365
    assert scale._unit == 'kN·m/m'
    assert scale._format_value(-2.0) == '-2,000'
    assert not scale.findChildren(QLabel)
    assert not scene._plate_actors['P1'].GetVisibility()
    assert not scene._result_actors

    scene.set_analysis_plate_diagrams_visible(False)
    assert not scene._plate_result_actors
    assert scale.isHidden()
    assert scene._plate_actors['P1'].GetVisibility()


def test_plate_selection_highlights_only_its_own_intersections(window):
    import pyvista as pv
    model, scene = window.model, window.scene
    scene.set_face_intersection_edges_enabled(True)
    model.add_plate(((0, -1, 0), (1.5, -1, 0), (1.5, 1, 0), (0, 1, 0)))
    model.add_plate(((2.5, -1, 0), (4, -1, 0), (4, 1, 0), (2.5, 1, 0)))
    model.update_bar_section('B1', 'Barra Retangular')
    model.update_member_profile('B1', 'R1', {'b': 300, 'h': 300})
    scene.render_model(model)
    scene.set_solid_members_visible(True)
    scene._plate_intersection_timer.stop()
    scene._refresh_plate_intersections()
    mesh = pv.wrap(scene._plate_intersection_actor.GetMapper().GetInput())
    plate_ids = np.asarray(mesh.cell_data['plate'])
    assert set(plate_ids) == {0, 1}
    scene.set_selection_highlight((('plate', 'P1'),))
    overlay = scene._plate_intersection_overlays['selected']
    assert overlay.GetMapper().GetInput().GetNumberOfLines() == int(np.count_nonzero(plate_ids == 0))
    assert scene._plate_edge_actors['P1'].GetProperty().GetColor() == pytest.approx((9/255, 105/255, 218/255))
    assert scene._plate_edge_actors['P2'].GetProperty().GetColor() != pytest.approx((9/255, 105/255, 218/255))


def test_plate_edge_selector_lists_only_free_edges(window):
    from PySide6.QtWidgets import QComboBox
    plate = window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    window.selected_action_name = 'Caso'
    window.palette.show_group('Ações')
    window.select_element('plate', plate.name, (2, 1.5, 0))
    panel = window.properties
    selector = panel.findChild(QComboBox, 'plateEdgeSelector')
    assert selector.count() == 1
    assert selector.currentData() == 3
    assert panel._plate_edge_index == 3
    panel._set_plate_edge_reference(plate.name, 'local')
    assert all(field.isEnabled() for field in panel._plate_edge_inputs.values())


def test_plate_edge_selector_unavailable_when_all_edges_have_bars(window):
    from PySide6.QtWidgets import QComboBox
    window.model.add_bar('B4', 'N4', 'N1')
    plate = window.model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    window.selected_action_name = 'Caso'
    window.palette.show_group('Ações')
    window.select_element('plate', plate.name, (2, 1.5, 0))
    panel = window.properties
    selector = panel.findChild(QComboBox, 'plateEdgeSelector')
    assert selector.currentText() == 'Não disponível'
    assert not selector.isEnabled()
    assert panel._plate_edge_index == -1
    assert all(not field.isEnabled() for field in panel._plate_edge_inputs.values())
    assert all(not button.isEnabled() for button in panel._plate_edge_variable_buttons.values())


def test_analysis_family_switch_renders_only_selected_family_in_deformation(window):
    from osa.domain import AnalysisResult, LoadCombination

    model, scene = window.model, window.scene
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    scene.render_model(model)
    nodes = {name: {"coordinates": point, "DZ": -0.01}
             for name, point in zip(("a", "b", "c", "d"),
                                    ((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))}
    model.analysis_results = [AnalysisResult(
        model.revision, "Result",
        member_results={"B1": {"samples": (
            {"x": 0, "deflection_z": 0}, {"x": 4, "deflection_z": -0.01},
        )}},
        plate_results={"P1": {"nodes": nodes, "elements": {"Q1": {"nodes": tuple(nodes)}}}},
    )]
    model.load_combinations["Result"] = LoadCombination("Result", action_group=model.selected_action_group)
    window.refresh_analysis_palette()
    scene.set_analysis_visible(True)
    palette = window.analysis_top_palette
    palette.diagram_selector.setCurrentText("Deformação Z (Dz)")
    assert scene._result_actors
    assert not scene._plate_result_actors
    assert scene._plate_actors['P1'].GetVisibility()

    palette.plate_diagrams_button.click()
    palette.diagram_selector.setCurrentText("Deformação Z (Dz)")
    assert not scene._result_actors
    assert scene._plate_result_actors
    assert not scene._plate_actors['P1'].GetVisibility()
    assert scene._member_line_actor.GetVisibility()

    palette.result_diagrams_button.click()
    assert scene._result_actors
    assert not scene._plate_result_actors
    assert scene._plate_actors['P1'].GetVisibility()


def test_plate_components_have_matching_contours_point_values_and_units(window):
    from osa.domain import AnalysisResult, LoadCombination

    model, scene = window.model, window.scene
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    scene.render_model(model)
    nodes = {name: {"coordinates": point}
             for name, point in zip(("a", "b", "c", "d"),
                                    ((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))}
    element = {"nodes": tuple(nodes), "moment": [11, 22, 33],
               "shear": [44, 55], "membrane": [66, 77, 88]}
    plate_result = {"nodes": nodes, "elements": {"Q1": element}}
    model.analysis_results = [AnalysisResult(model.revision, "Result", plate_results={"P1": plate_result})]
    model.load_combinations["Result"] = LoadCombination("Result", action_group=model.selected_action_group)
    window.refresh_analysis_palette()
    scene.set_analysis_visible(True)
    palette = window.analysis_top_palette
    palette.plate_diagrams_button.click()
    for diagram, value, unit in (
        ("Fletor X (Mx)", -11, "kN·m/m"),
        ("Fletor Y (My)", -22, "kN·m/m"),
        ("Momento volvente XY (Mxy)", 33, "kN·m/m"),
        ("Cortante X (Qx)", 44, "kN/m"),
        ("Cortante Y (Qy)", 55, "kN/m"),
        ("Tensão normal X (σx)", 66, "kN/m²"),
        ("Tensão normal Y (σy)", 77, "kN/m²"),
        ("Tensão de cisalhamento XY (τxy)", 88, "kN/m²"),
    ):
        palette.diagram_selector.setCurrentText(diagram)
        assert scene._result_color_scale_widget._unit == unit
        assert window._sample_analysis_plate(plate_result, diagram, np.array([2, 1.5, 0])) == pytest.approx(value)
        assert not scene._result_actors
        mapper = scene._plate_result_actors[0].GetMapper()
        mapper.Update()
        surface = mapper.GetInput()
        import pyvista as pv
        assert np.allclose(pv.wrap(surface)["result_value"], value)


def test_analysis_selector_widths_stay_fixed_after_style_polish_and_family_changes():
    from PySide6.QtGui import QFont
    from PySide6.QtTest import QTest

    app = QApplication.instance() or QApplication([])
    previous_font = app.font()
    app.setFont(QFont('Sans', 12))
    window = MainWindow()
    try:
        window.show()
        window.show_editor()
        palette = window.analysis_top_palette
        palette.set_analysis_visible(True)
        palette.set_combinations(('Combinação 01',))
        palette.set_analysis_ready(True)
        measurements = []
        for kind in ('bar', 'plate', 'bar', 'plate'):
            palette.result_kind_switch._buttons[kind].click()
            QTest.qWait(200)
            measurements.append((palette.width(), palette.combination_selector.width(),
                                 palette.diagram_selector.width()))
            for selector in (palette.combination_selector, palette.diagram_selector):
                assert selector.minimumWidth() == selector.maximumWidth() == selector.width()
        assert len(set(measurements)) == 1
    finally:
        window.scene.plotter.close()
        window.hide()
        window.deleteLater()
        app.processEvents()
        app.setFont(previous_font)


def test_support_reactions_overlay_nodes_and_supports_and_clear_on_view_changes(window):
    from osa.domain import AnalysisResult

    model, scene = window.model, window.scene
    model.update_node_supports('N1', (True,) * 6)
    scene.render_model(model)
    model.analysis_results = [AnalysisResult(model.revision, 'Result', node_results={
        'N1': {'RXN_FX': 2.5, 'RXN_FY': -2.2, 'RXN_FZ': 19.7,
               'RXN_MX': 2.5, 'RXN_MY': -2.2, 'RXN_MZ': 0.02},
    })]
    scene.set_analysis_result('Result', 'Reações de apoio')
    scene.set_analysis_visible(True)
    overlay = scene._reaction_overlay_renderer
    actors = tuple(scene._result_actors)
    assert actors
    assert overlay.GetLayer() > scene.plotter.renderer.GetLayer()
    assert overlay.GetPreserveDepthBuffer() == 0
    assert overlay.GetActiveCamera() is scene.plotter.renderer.GetActiveCamera()
    assert scene.plotter.renderer.HasViewProp(scene._node_actor)
    assert scene.plotter.renderer.HasViewProp(scene._support_actor)
    for actor in actors:
        assert overlay.HasViewProp(actor)
        assert not scene.plotter.renderer.HasViewProp(actor)

    scene.set_analysis_visible(False)
    assert all(not actor.GetVisibility() for actor in actors)
    scene.set_analysis_visible(True)
    assert all(actor.GetVisibility() for actor in scene._result_actors)
    scene.render_model(model)
    assert all(not overlay.HasViewProp(actor) for actor in actors)
    assert overlay.GetViewProps().GetNumberOfItems() == len(scene._result_actors)
    scene.set_analysis_result('Result', 'Normal')
    assert overlay.GetViewProps().GetNumberOfItems() == 0


def test_plate_connection_selector_separates_bars_neighbors_and_both(window):
    model = window.model
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    model.add_plate(((4, 0, 0), (6, 0, 0), (6, 3, 0), (4, 3, 0)))

    def controls():
        panel = window.properties
        panel.show_for('plate', 'P1', 'Geometria')
        fields = plate_connection_selectors(window)
        edge = fields['Aresta da placa']
        edge.setCurrentIndex(edge.findData(1))
        return (fields['Destino da vinculação da aresta da placa'],
                fields['Vinculação da aresta da placa'])

    destination, state = controls()
    assert [destination.itemData(i) for i in range(destination.count())] == ['bars', 'plates', 'both']
    assert 'Articulado' in [state.itemText(i) for i in range(state.count())]
    destination.setCurrentIndex(destination.findData('plates'))
    state.setCurrentIndex(state.findData('fixed'))
    assert dict(model.plates['P1'].edge_plate_connections)[1] == 'fixed'
    assert dict(model.plates['P2'].edge_plate_connections)[3] == 'fixed'
    assert dict(model.plates['P1'].edge_connections)[1] == 'supported'

    destination, state = controls()
    destination.setCurrentIndex(destination.findData('bars'))
    state.setCurrentIndex(state.findData('free'))
    assert dict(model.plates['P1'].edge_connections)[1] == 'free'
    assert dict(model.plates['P1'].edge_plate_connections)[1] == 'fixed'

    destination, state = controls()
    destination.setCurrentIndex(destination.findData('both'))
    assert state.currentIndex() == -1
    state.setCurrentIndex(state.findData('supported'))
    assert dict(model.plates['P1'].edge_connections)[1] == 'supported'
    assert dict(model.plates['P1'].edge_plate_connections)[1] == 'supported'
    assert dict(model.plates['P2'].edge_plate_connections)[3] == 'supported'


def test_plate_connection_selector_shows_neighbor_edges_without_bars(window):
    model = window.model
    model.add_plate(((10, 0, 0), (12, 0, 0), (12, 2, 0), (10, 2, 0)))
    model.add_plate(((12, 0, 0), (14, 0, 0), (14, 2, 0), (12, 2, 0)))
    panel = window.properties
    panel.show_for('plate', 'P1', 'Geometria')
    fields = plate_connection_selectors(window)
    edge = fields['Aresta da placa']
    destination = fields['Destino da vinculação da aresta da placa']
    assert edge.count() == 1
    assert edge.currentData() == 1
    assert 'P2' in edge.currentText()
    assert destination.count() == 1
    assert destination.currentData() == 'plates'
