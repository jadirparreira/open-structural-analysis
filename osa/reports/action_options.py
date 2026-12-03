"""Visibility selections for action illustrations in the general report."""

from copy import copy


def action_scene_settings(model, settings):
    names = ["Completo", *(name for name in getattr(model, "scene_views", {}) if name != "Completo")]
    saved = settings.get("actions_scene_views", {})
    return {name: bool(saved.get(name, name == "Completo")) for name in names}


def action_model_view(model, name):
    """Return the analytical model filtered to one saved visibility view."""
    from osa.domain.scene_views import visible_node_names

    hidden_bars = model.scene_views.get(name, ()) if name != "Completo" else ()
    hidden_rigid = model.scene_view_hidden_rigid_bars.get(name, ()) if name != "Completo" else ()
    hidden_plates = model.scene_view_hidden_plates.get(name, ()) if name != "Completo" else ()
    view = copy(model)
    view.bars = {key: bar for key, bar in model.bars.items() if key not in hidden_bars}
    view.rigid_bars = {key: bar for key, bar in model.rigid_bars.items() if key not in hidden_rigid}
    view.plates = {key: plate for key, plate in getattr(model, "plates", {}).items() if key not in hidden_plates}
    nodes = visible_node_names(model, hidden_bars, hidden_rigid, hidden_plates)
    view.nodes = {key: node for key, node in model.nodes.items() if key in nodes}
    return view
