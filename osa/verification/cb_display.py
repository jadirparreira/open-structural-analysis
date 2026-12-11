"""Informational moment-gradient factor for the calculator."""

from itertools import pairwise
from math import isfinite

import numpy as np

from osa.domain.member_axes import member_basis
from osa.verification.elements import VerificationElement, verification_elements
from osa.verification.restraints import MemberChainRestraints, restraint_lengths


def calculator_cb(model, names):
    """Calculate for the governing flexion combination when the interval is known.

    This is an informational evaluation of 5.4.2.3(a), assuming transverse
    loads at mid-depth and the applicable lateral restraints. It does not
    change the values used by the verification routines.
    """
    names = tuple(names)
    unavailable = lambda reason: {"reason": reason}
    if not names:
        return unavailable('Selecione um elemento.')
    if getattr(model, '_analysis_results_outdated', False):
        return unavailable('A análise está desatualizada. Execute-a novamente.')
    element = next((item for item in verification_elements(model) if set(item.member_names) == set(names)), None)
    group = None
    if element is None and len(names) == 1 and names[0] in model.bars:
        group = model.verification_group_for(names[0])
        member_name = names[0]
        custom_name = model.verification_element_names.get(member_name, "").strip()
        display_name = f"{custom_name} ({member_name})" if custom_name else member_name
        element = VerificationElement(f"bar:{member_name}", display_name, (member_name,))
    if element is None:
        return unavailable('Elemento de verificação não encontrado.')
    members = [model.bars[name] for name in names]
    if len({member.section for member in members}) != 1:
        return unavailable('O grupo contém seções diferentes.')
    family = members[0].section
    if family not in {'W Laminado', 'HP Laminado', 'I Laminado', 'U Laminado'}:
        return unavailable('A expressão informativa não está implementada para esta seção e eixo de flexão.')
    if any(dict(member.calculation_property_overrides).get('Lb') is not None for member in members):
        return unavailable('Lb foi definido manualmente sem a localização do trecho destravado.')
    if any(dict(member.calculation_property_overrides).get('Ly') is not None for member in members):
        return unavailable('Lb acompanha Ly manual, mas a localização do trecho destravado não foi definida.')
    summary = model.verification_results.get(element.key)
    if summary is None and len(names) == 1:
        if group is None:
            group = model.verification_group_for(names[0])
        if group is not None:
            grouped_result = model.verification_results.get(
                f"group:{'|'.join(group['members'])}", {},
            )
            summary = (grouped_result.get("individual_results") or {}).get(names[0])
            # Older saved grouped results do not contain per-bar summaries.
            if summary is None:
                summary = grouped_result
    summary = summary or {}
    checks = summary.get('checks') or {}
    candidates = [(checks.get('flexion_y') or {}, 'moment_y'), (checks.get('flexion_z') or {}, 'moment_z')]
    candidates = [(check, axis) for check, axis in candidates
                  if check.get('status') == 'checked' and isinstance(check.get('utilization'), (int, float))
                  and isfinite(check['utilization'])]
    if not candidates:
        return unavailable('Verifique o perfil para identificar a combinação e o eixo de flexão governantes.')
    check, field = max(candidates, key=lambda item: item[0]['utilization'])
    if field != 'moment_y':
        return unavailable('A expressão informativa ainda não está implementada para a flexão governante em Z.')
    combination = check.get('critical_combination')
    result = next((item for item in model.analysis_results
                   if item.model_revision == model.revision and item.load_reference == combination), None)
    if result is None:
        return unavailable('Resultado atual da combinação governante indisponível.')
    try:
        from osa.memorial_data import member_section_properties
        props = member_section_properties(members[0])
        thickness = props['tw'] / 10.0
        restraint = restraint_lengths(model, element, model.analysis_results, {'Iy': props['Iz'], 'tw': thickness})
        interval = restraint.modes['Lb']['governing_interval_m']
        topology = MemberChainRestraints(model, getattr(model, 'minimum_bar_restraint_angle_degrees', 30.0))
        _, basis, origin, _ = topology._element_chain(element)
        chain, stations, _, _, _ = topology._connected_collinear_chain(element, basis, origin)
        direction = np.asarray(basis[0], dtype=float)
        curve = []
        coverage = []
        for bar in chain:
            start, end = stations[bar.start_node], stations[bar.end_node]
            left, right = sorted((start, end))
            if right <= interval[0] or left >= interval[1]:
                continue
            bar_basis = member_basis(model.nodes[bar.start_node], model.nodes[bar.end_node], bar.rotation)
            if (bar_basis is None or float(np.asarray(bar_basis[0]) @ direction) < 0.999999
                    or float(np.asarray(bar_basis[1]) @ np.asarray(basis[1])) < 0.999999
                    or float(np.asarray(bar_basis[2]) @ np.asarray(basis[2])) < 0.999999):
                return unavailable('O trecho contém barras com sentidos locais incompatíveis.')
            samples = result.member_results.get(bar.name, {}).get('samples', ())
            values = sorted((float(s['x']), float(s[field])) for s in samples if 'x' in s and field in s)
            length = right - left
            if len(values) < 2 or values[0][0] > 1e-6 or values[-1][0] < length - 1e-6:
                return unavailable('O diagrama de momentos não cobre o trecho destravado.')
            if not all(isfinite(x) and isfinite(y) for x, y in values):
                return unavailable('O diagrama de momentos contém valores inválidos.')
            curve.extend((start + x, y) for x, y in values)
            coverage.append((left, right))
        if not curve or not coverage:
            return unavailable('Não há resultados de momento para o trecho destravado.')
        coverage.sort()
        boundary = interval[0]
        for left, right in coverage:
            if left > boundary + 1e-6:
                return unavailable('Há uma lacuna no diagrama do trecho destravado.')
            boundary = max(boundary, right)
        if boundary < interval[1] - 1e-6:
            return unavailable('O diagrama de momentos não cobre o trecho destravado.')
        curve.sort()
        def interpolate(x):
            for (x0, y0), (x1, y1) in pairwise(curve):
                if x0 <= x <= x1 and x1 > x0:
                    return y0 + (y1-y0) * (x-x0) / (x1-x0)
            raise ValueError('ponto fora do diagrama')
        lo, hi = interval
        diagram = [(lo, interpolate(lo))] + [(x, y) for x, y in curve if lo < x < hi] + [(hi, interpolate(hi))]
        maximum = max(abs(y) for _, y in diagram)
        if maximum <= 1e-12:
            return unavailable('O momento fletor no trecho é nulo.')
        ma, mb, mc = (abs(interpolate(lo + (hi-lo)*fraction)) for fraction in (.25, .5, .75))
        cb = 12.5 * maximum / (2.5*maximum + 3*ma + 4*mb + 3*mc)
        nodes = sorted(
            (position, name) for name, position in stations.items()
            if lo - 1e-8 <= position <= hi + 1e-8
        )
        # Match the sign convention used by the application's moment diagrams:
        # the displayed moment has the opposite sign to the analysis result.
        display_diagram = [(position, -moment) for position, moment in diagram]
        return {'value': cb, 'combination': combination, 'interval': interval, 'axis': 'Y',
                'mmax': maximum, 'ma': ma, 'mb': mb, 'mc': mc, 'diagram': display_diagram, 'nodes': nodes}
    except (KeyError, TypeError, ValueError, ZeroDivisionError, ArithmeticError):
        return unavailable('Não foi possível determinar o diagrama e o intervalo destravado com os dados disponíveis.')
