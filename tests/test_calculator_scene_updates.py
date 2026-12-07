"""Calculator edits update model data before refreshing the hidden scene."""

import os
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from osa.ui.main_window import MainWindow


def _window(*, selfweight=False):
    scene = SimpleNamespace(update_member_geometry=Mock())
    calculator = object()
    actions = {'SW': SimpleNamespace(target='B1', kind='member_distributed_force_selfweight_Z')} if selfweight else {}
    return SimpleNamespace(
        model=SimpleNamespace(_preserve_analysis_on_touch=True, actions=actions),
        scene=scene,
        verification_calculator=calculator,
        view_stack=SimpleNamespace(currentWidget=Mock(return_value=calculator)),
        model_service=SimpleNamespace(member_selfweight=Mock(return_value=1.25)),
        action_service=SimpleNamespace(update_selfweight_member=Mock(return_value=True)),
        refresh_action_palette=Mock(),
        refresh_scene=Mock(),
    )


def test_calculator_coalesces_scene_updates_until_return_to_model():
    window = _window()
    for name in ('B1', 'B2', 'B1'):
        MainWindow.refresh_member_geometry(window, name)
    window.scene.update_member_geometry.assert_not_called()
    MainWindow._refresh_deferred_calculator_scene(window, 0)
    window.refresh_scene.assert_not_called()
    window.view_stack.currentWidget.return_value = window.scene
    MainWindow._refresh_deferred_calculator_scene(window, 1)
    window.refresh_scene.assert_called_once_with()
    MainWindow._refresh_deferred_calculator_scene(window, 1)
    window.refresh_scene.assert_called_once_with()


def test_calculator_updates_selfweight_immediately_and_defers_palette_and_render():
    window = _window(selfweight=True)
    MainWindow.refresh_member_geometry(window, 'B1')
    window.action_service.update_selfweight_member.assert_called_once_with('B1', 1.25)
    window.refresh_action_palette.assert_not_called()
    window.refresh_scene.assert_not_called()
    window.view_stack.currentWidget.return_value = window.scene
    MainWindow._refresh_deferred_calculator_scene(window, 1)
    window.refresh_action_palette.assert_called_once_with()
    window.refresh_scene.assert_called_once_with()


def test_model_workspace_keeps_immediate_geometry_updates():
    window = _window()
    window.view_stack.currentWidget.return_value = window.scene
    MainWindow.refresh_member_geometry(window, 'B1')
    window.scene.update_member_geometry.assert_called_once_with('B1')
