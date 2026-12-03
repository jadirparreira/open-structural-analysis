"""Compact extrema tables for members and plates, separately for each combination."""
from dataclasses import dataclass
from math import dist, isfinite, sqrt

from osa.analysis.plate_postprocessing import enrich_plate_result
from osa.rendering.analysis_diagrams import PLATE_FIELDS
from osa.rendering.result_renderer import ResultRenderer

from .geometry_annexes import _table
from .latex import tex_escape

_BAR_FIELDS = (('N', 'Normal'), ('Vy', 'Cortante Y'), ('Vz', 'Cortante Z'),
               ('T', 'Torsor'), ('My', 'Fletor Y'), ('Mz', 'Fletor Z'))
_PLATE_GROUPS = (
    ('Momentos fletores e volvente', ('Mx', 'My', 'Mxy'),
     ('Fletor X (Mx)', 'Fletor Y (My)', 'Momento volvente XY (Mxy)')),
    ('Cortantes', ('Qx', 'Qy'), ('Cortante X (Qx)', 'Cortante Y (Qy)')),
    ('Tensões de membrana', ('σx', 'σy', 'τxy'),
     ('Tensão normal X (σx)', 'Tensão normal Y (σy)', 'Tensão de cisalhamento XY (τxy)')),
    ('Wood-Armer', ('Mwx,sup', 'Mwy,sup', 'Mwx,inf', 'Mwy,inf'),
     ('Wood-Armer X superior (Mwx,sup)', 'Wood-Armer Y superior (Mwy,sup)',
      'Wood-Armer X inferior (Mwx,inf)', 'Wood-Armer Y inferior (Mwy,inf)')),
    ('Von Mises', ('σvm,sup', 'σvm,inf', 'σvm,máx'),
     ('Von Mises superior (σvm,sup)', 'Von Mises inferior (σvm,inf)', 'Von Mises máximo (σvm,máx)')),
)


def _finite(value):
    if value is None:
        return None
    value = float(value)
    return value if isfinite(value) else None


def _value(value, factor=1):
    value = _finite(value)
    if value is None:
        return '—'
    value = round(value * factor, 3)
    return f'{value if value else 0:.3f}'.replace('.', ',')


def _total_displacement(values, keys):
    components = [_finite(values.get(key)) for key in keys]
    return sqrt(sum(value * value for value in components)) if all(value is not None for value in components) else None


@dataclass(frozen=True)
class Extreme:
    value: float
    combination: str
    position: float | tuple | None


@dataclass
class Envelope:
    minimum: Extreme | None = None
    maximum: Extreme | None = None

    def include(self, value, combination, position):
        value = _finite(value)
        if value is None:
            return
        point = Extreme(value, combination, position)
        # Compare unrounded values; rounding is only for presentation.
        if self.minimum is None or value < self.minimum.value:
            self.minimum = point
        if self.maximum is None or value > self.maximum.value:
            self.maximum = point


def _member_samples(model, bar, member_result):
    samples = member_result.get('samples', ())
    if samples:
        return samples
    start, end = model.nodes[bar.start_node], model.nodes[bar.end_node]
    length = dist((start.x, start.y, start.z), (end.x, end.y, end.z))
    return [dict(values, x=x) for key, x in (('start', 0), ('end', length))
            if (values := member_result.get(key))]


def _component(values, index):
    return values[index] if values is not None and len(values) > index else None


def _coordinates(values):
    if values is None or len(values) != 3 or any(_finite(value) is None for value in values):
        return None
    return tuple(float(value) for value in values)


def _position(point):
    if isinstance(point, tuple):
        return '; '.join(_value(value) for value in point)
    return _value(point)


def _collect(model, combinations, results, codes):
    bars, plates, bar_displacements, plate_displacements = {}, {}, {}, {}

    def include(storage, field, name, value, code, position):
        if _finite(value) is not None:
            storage.setdefault(field, {}).setdefault(name, Envelope()).include(value, code, position)

    for combination in combinations:
        result, code = results[combination.name], codes[combination.name]
        for name, bar in model.bars.items():
            values = result.member_results.get(name)
            if not values:
                continue
            for sample in _member_samples(model, bar, values):
                position = sample.get('x')
                for symbol, diagram in _BAR_FIELDS:
                    key, _axis, _unit, sign, _geometry = ResultRenderer.DIAGRAMS[diagram]
                    value = _finite(sample.get(key))
                    include(bars, symbol, name, value * sign if value is not None else None, code, position)
                value = _total_displacement(sample, ('deflection_x', 'deflection_y', 'deflection_z'))
                if value is not None:
                    bar_displacements.setdefault(name, Envelope()).include(value * 1000, code, position)
        for name, plate in model.plates.items():
            original = result.plate_results.get(name)
            if not original:
                continue
            data = enrich_plate_result(original, plate=plate)
            nodes = data.get('nodes', {})
            for node in nodes.values():
                value = _total_displacement(node, ('DX', 'DY', 'DZ'))
                if value is not None:
                    plate_displacements.setdefault(name, Envelope()).include(
                        value * 1000, code, _coordinates(node.get('coordinates')),
                    )
            for element in data.get('elements', {}).values():
                names = element.get('nodes', ())
                coordinates = [_coordinates(nodes.get(node, {}).get('coordinates')) for node in names]
                center = (tuple(sum(point[axis] for point in coordinates) / len(coordinates) for axis in range(3))
                          if coordinates and all(point is not None for point in coordinates) else None)
                for diagram, (key, index, _unit, sign) in PLATE_FIELDS.items():
                    value = _finite(_component(element.get(key), index))
                    include(plates, diagram, name, value * sign if value is not None else None, code, center)
                    for node, components in zip(names, element.get(key + '_nodal', ())):
                        value = _finite(_component(components, index))
                        include(plates, diagram, name, value * sign if value is not None else None,
                                code, _coordinates(nodes.get(node, {}).get('coordinates')))
    return bars, plates, bar_displacements, plate_displacements


def _bar_tables(model, fields, displacements, suffix):
    tables = []
    for symbol, diagram in _BAR_FIELDS:
        values = fields.get(symbol, {})
        if not values:
            continue
        unit = ResultRenderer.DIAGRAMS[diagram][2]
        rows = []
        for name in model.bars:
            envelope = values.get(name)
            if envelope is None:
                continue
            low, high = envelope.minimum, envelope.maximum
            rows.append((name, _value(low.value), _position(low.position), _value(high.value), _position(high.position)))
        headers = ('Barra', f'{symbol} mín. ({unit})', 'x (m)', f'{symbol} máx. ({unit})', 'x (m)')
        tables.append(_table(
            f'{diagram} de barras — {suffix}', headers, 'lrrrr', rows,
            include_heading=False,
        ))
    if displacements:
        rows = []
        for name in model.bars:
            if name not in displacements:
                continue
            point = displacements[name].maximum
            rows.append((name, _value(point.value), _position(point.position)))
        headers = ('Barra', 'Deslocamento máx. (mm)', 'x (m)')
        tables.append(_table(f'Deslocamento total máximo de barras — {suffix}', headers,
                             'lrr', rows, include_heading=False))
    if not tables:
        return ''
    note = 'Esforços nos eixos locais; deslocamentos globais, sem amplificação. x é medido a partir do nó inicial.'
    return '\\subsubsection{Resultados resumidos de barras}\n' + tex_escape(note) + '\n' + '\n'.join(tables)


def _plate_tables(model, fields, displacements, suffix):
    tables = []
    for label, symbols, diagrams in _PLATE_GROUPS:
        rows = []
        for name in model.plates:
            for symbol, diagram in zip(symbols, diagrams, strict=True):
                envelope = fields.get(diagram, {}).get(name)
                if envelope is None:
                    continue
                for extreme, point in (('Mínimo', envelope.minimum), ('Máximo', envelope.maximum)):
                    rows.append((name, symbol, extreme, _value(point.value),
                                 _position(point.position)))
        if not rows:
            continue
        unit = PLATE_FIELDS[diagrams[0]][2]
        headers = ('Placa', 'Grandeza', 'Extremo', 'Valor', 'Posição (m)')
        tables.append(_table(f'{label} de placas ({unit}) — {suffix}', headers,
                             'lllrp{0.34\\textwidth}',
                             rows, include_heading=False))
    if displacements:
        rows = []
        for name in model.plates:
            if name not in displacements:
                continue
            point = displacements[name].maximum
            rows.append((name, _value(point.value), _position(point.position)))
        headers = ('Placa', 'Deslocamento máx. (mm)', 'Posição (m)')
        tables.append(_table(f'Deslocamento total máximo de placas — {suffix}', headers,
                             'lrp{0.34\\textwidth}', rows, include_heading=False))
    if not tables:
        return ''
    note = ('Extremos nos centros e nós dos elementos finitos, sem média entre elementos. '
            'Posições globais apresentadas como X; Y; Z. Deslocamentos sem amplificação gráfica.')
    return '\\subsubsection{Resultados resumidos de placas}\n' + tex_escape(note) + '\n' + '\n'.join(tables)


def result_annexes(model):
    results = {result.load_reference: result for result in getattr(model, 'analysis_results', ())}
    combinations = [item for item in model.load_combinations.values()
                    if item.name in results and item.action_group in (None, model.selected_action_group)]
    parts = []
    for combination in combinations:
        codes = {combination.name: combination.name}
        bars, plates, bar_displacements, plate_displacements = _collect(model, [combination], results, codes)
        suffix = f'{combination.name} ({combination.limit_state})'
        body = '\n'.join(filter(None, (
            _bar_tables(model, bars, bar_displacements, suffix),
            _plate_tables(model, plates, plate_displacements, suffix),
        )))
        if body:
            parts.extend([f'\\subsection{{Combinação {tex_escape(suffix)}}}', body])
    if not parts:
        return ''
    note = 'Valores extremos por combinação, com a mesma convenção de sinais da análise.'
    return tex_escape(note) + '\n' + '\n'.join(parts)
