"""Result settings per model visibility view, including older project defaults."""
from copy import deepcopy


def result_scene_settings(model, settings):
    names = ['Completo', *(name for name in getattr(model, 'scene_views', {}) if name != 'Completo')]
    saved = settings.get('results_scene_views', {})
    result = {}
    for name in names:
        source = saved.get(name, settings if name == 'Completo' else {})
        result[name] = {
            'enabled': bool(source.get('enabled', name == 'Completo')),
            'results_bar_diagrams': deepcopy(source.get('results_bar_diagrams', {})),
            'results_plate_diagrams': deepcopy(source.get('results_plate_diagrams', {})),
            'results_show_deformation': bool(source.get('results_show_deformation', True)),
            'deformation_scale': float(source.get('deformation_scale', 50)),
        }
    return result


def result_model_view(model, name):
    """Filter both geometry and result samples by a model visibility view."""
    from copy import copy
    from dataclasses import replace

    from osa.domain.scene_views import visible_node_names

    hidden_bars = model.scene_views.get(name, ()) if name != 'Completo' else ()
    hidden_rigid = model.scene_view_hidden_rigid_bars.get(name, ()) if name != 'Completo' else ()
    hidden_plates = model.scene_view_hidden_plates.get(name, ()) if name != 'Completo' else ()
    view = copy(model)
    view.bars = {key: bar for key, bar in model.bars.items() if key not in hidden_bars}
    view.rigid_bars = {key: bar for key, bar in model.rigid_bars.items() if key not in hidden_rigid}
    view.plates = {key: plate for key, plate in model.plates.items() if key not in hidden_plates}
    visible_nodes = visible_node_names(model, hidden_bars, hidden_rigid, hidden_plates)
    view.nodes = {key: node for key, node in model.nodes.items() if key in visible_nodes}
    view.analysis_results = [replace(
        result,
        node_results={key: value for key, value in result.node_results.items() if key in view.nodes},
        member_results={key: value for key, value in result.member_results.items() if key in view.bars},
        plate_results={key: value for key, value in result.plate_results.items() if key in view.plates},
    ) for result in model.analysis_results]
    return view
