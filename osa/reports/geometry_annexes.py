"""Listas de geometria, restrições e vinculações com o padrão booktabs."""

from math import dist, sqrt

from .geometry_options import GEOMETRY_ANNEXES
from .latex import tex_escape


def _table(title, headers, columns, rows, note="", *, include_heading=True):
    if not rows:
        return ""
    heading = " & ".join(tex_escape(label) for label in headers) + r"\\"
    body = "\n".join(" & ".join(tex_escape(value) for value in row) + r"\\" for row in rows)
    # Keep the explanation, caption and first result rows together at page breaks.
    reserve = r"\par\ifdim\dimexpr\pagegoal-\pagetotal\relax<6cm\relax\newpage\fi" + "\n" if not include_heading else ""
    return (
        reserve + (f"\\subsection{{{tex_escape(title)}}}\n" if include_heading else "")
        + (tex_escape(note) + "\n" if note else "")
        + "{\\small\n"
        "\\setlength{\\tabcolsep}{4pt}\n"
        f"\\begin{{longtable}}{{{columns}}}\n"
        f"\\caption{{{tex_escape(title)}}}\\\\\n\\toprule\n"
        f"{heading}\n\\midrule\n\\endfirsthead\n"
        f"\\toprule\n{heading}\n\\midrule\n\\endhead\n"
        "\\bottomrule\n\\endfoot\n"
        f"{body}\n\\end{{longtable}}\n}}\n"
    )


def _value(value):
    return f"{float(value):.3f}".replace(".", ",")


def _restraint(fixed, stiffness, direction):
    if not fixed:
        return "L"
    if stiffness > 0:
        return f"E={_value(stiffness)} ({direction})"
    return "R"


def _vertex_nodes(model, plate):
    coordinates = {(node.x, node.y, node.z): name for name, node in model.nodes.items()}
    return [
        plate.vertex_nodes[index] if index < len(plate.vertex_nodes)
        else coordinates.get(tuple(point), "—")
        for index, point in enumerate(plate.contour)
    ]


def _edges_overlap(first, second, tolerance=1e-7):
    start, end = first
    length = dist(start, end)
    if length <= tolerance:
        return False
    axis = tuple((b - a) / length for a, b in zip(start, end))
    projections = []
    for point in second:
        offset = tuple(value - origin for value, origin in zip(point, start))
        position = sum(value * direction for value, direction in zip(offset, axis))
        distance = sqrt(sum((value - position * direction) ** 2 for value, direction in zip(offset, axis)))
        if distance > tolerance:
            return False
        projections.append(position)
    return min(length, max(projections)) - max(0.0, min(projections)) > tolerance


def _edge_supports(model, plate, index):
    edge = (plate.contour[index], plate.contour[(index + 1) % len(plate.contour)])
    labels = [
        ("Barra " if name in model.bars else "BR ") + name
        for name in model.plate_edge_bars(plate.name, index, include_rigid=True)
    ]
    for name, other in model.plates.items():
        if name == plate.name:
            continue
        edges = zip(other.contour, (*other.contour[1:], other.contour[0]))
        if any(_edges_overlap(edge, other_edge) for other_edge in edges):
            labels.append("Placa " + name)
    return labels


def geometry_annexes(model, enabled=None):
    enabled = enabled or {}
    output = []
    for key, title in GEOMETRY_ANNEXES:
        if not enabled.get(key, False):
            continue
        rows = []
        note = ""
        if key == "nodes_coordinates":
            headers, columns = ("Nó", "X (m)", "Y (m)", "Z (m)"), "lrrr"
            rows = [(node.name, _value(node.x), _value(node.y), _value(node.z)) for node in model.nodes.values()]
            note = "Coordenadas referidas aos eixos globais do modelo."
        elif key == "nodes_restraints":
            headers = ("Nó", "Dado", "Dx", "Dy", "Dz", "Rx", "Ry", "Rz")
            columns = "p{0.12\\textwidth}p{0.13\\textwidth}" + "p{0.095\\textwidth}" * 6
            for node in model.nodes.values():
                elastic = tuple(node.supports[i] and node.support_stiffness[i] > 0 for i in range(6))
                rows.append((node.name, "Condição", *(
                    f"E ({node.support_directions[i]})" if elastic[i] else ("R" if node.supports[i] else "L")
                    for i in range(6)
                )))
                if any(elastic):
                    rows.append(("", "Rigidez", *(
                        _value(node.support_stiffness[i]) if elastic[i] else "—"
                        for i in range(6)
                    )))
            note = (
                "Eixos globais. L: livre; R: restrito; E: apoio elástico. "
                "A linha Rigidez apresenta os valores das rigidezes dos apoios elásticos: "
                "rigidez translacional em kN/m (Dx, Dy e Dz) e rigidez rotacional em kN·m/rad (Rx, Ry e Rz). "
                "Sentidos de atuação: = bilateral; + positivo; - negativo. "
                "O traço indica que não há apoio elástico ativo naquele grau de liberdade."
            )
        elif key == "members_coordinates":
            headers, columns = ("Tipo", "Barra", "Seção", "Nó inicial", "Nó final"), "llp{0.32\\textwidth}ll"
            rows = [
                (
                    kind, member.name,
                    (member.profile or member.section or "Sem seção") if kind == "Analítica" else "—",
                    member.start_node, member.end_node,
                )
                for kind, elements in (("Analítica", model.bars), ("Rígida", model.rigid_bars))
                for member in elements.values()
            ]
            note = "A geometria de cada barra é identificada pelos nós inicial e final."
        elif key == "members_connections":
            headers = ("Barra", "Ext.", "Nó", "Dx", "Dy", "Dz", "Rx", "Ry", "Rz")
            columns = "p{0.13\\textwidth}ll" + "p{0.075\\textwidth}" * 6
            for kind, elements in (("Analítica", model.bars), ("Rígida", model.rigid_bars)):
                for member in elements.values():
                    for endpoint, node_name, offset in (("A", member.start_node, 0), ("B", member.end_node, 1)):
                        states = []
                        for dof in range(6):
                            index = dof * 2 + offset
                            state = "R"
                            if kind == "Analítica":
                                if member.releases[index]:
                                    state = "L"
                                elif dof >= 3:
                                    percent = member.rotation_flexibility_percent[(dof - 3) * 2 + offset]
                                    if percent:
                                        state = f"F={percent}%"
                            states.append(state)
                        name = member.name if kind == "Analítica" else f"BR {member.name}"
                        rows.append((name, endpoint, node_name, *states))
            note = (
                "Eixos locais das barras. A: extremidade inicial; B: extremidade final. "
                "L: liberado; R: rígido; F: percentual de flexibilização rotacional. BR: barra rígida."
            )
        elif key == "plates_coordinates":
            headers = ("Placa", "Seção (mm)", "Vértice", "Nó", "X (m)", "Y (m)", "Z (m)")
            columns = "lp{0.15\\textwidth}llrrr"
            for plate in model.plates.values():
                section = f"R {plate.thickness_mm:.2f}".replace(".", ",")
                for index, (point, node_name) in enumerate(zip(plate.contour, _vertex_nodes(model, plate))):
                    rows.append((plate.name, section, str(index + 1), node_name, *(_value(value) for value in point)))
            note = (
                "Vértices apresentados na ordem do contorno; coordenadas nos eixos globais. "
                "R identifica a seção transversal retangular, seguida da espessura em milímetros."
            )
        elif key == "plates_restraints":
            headers, columns = ("Placa", "Dx", "Dy", "Dz"), "p{0.16\\textwidth}" + "p{0.23\\textwidth}" * 3
            for plate in model.plates.values():
                rows.append((plate.name, *(
                    _restraint(plate.restrictions[i], plate.restriction_stiffness[i], plate.restriction_directions[i])
                    for i in range(3)
                )))
            note = (
                "Restrições de translação distribuídas na superfície, nos eixos globais. "
                "L: livre; R: restrito; E: coeficiente de mola distribuída em kN/m³. "
                "Sentidos: = bilateral; + positivo; - negativo."
            )
        else:
            headers = ("Placa", "Aresta", "Nó inicial", "Nó final", "Vinculação", "Elementos de contorno")
            columns = "llp{0.12\\textwidth}p{0.12\\textwidth}p{0.16\\textwidth}p{0.24\\textwidth}"
            for plate in model.plates.values():
                vertices = _vertex_nodes(model, plate)
                connections = dict(plate.edge_connections)
                for index, node_name in enumerate(vertices):
                    supports = _edge_supports(model, plate, index)
                    bars = model.plate_edge_bars(plate.name, index, include_rigid=True)
                    state = connections.get(index, "fixed") if bars else "free"
                    labels = {"free": "Livre", "supported": "Articulado", "fixed": "Engastado"}
                    neighbors = model.plate_edge_plates(plate.name, index)
                    bar_label = labels.get(state, state)
                    if neighbors:
                        plate_state = dict(plate.edge_plate_connections).get(index, "fixed")
                        label = ((f"Barras: {bar_label}; " if bars else "")
                                 + f"Placas: {labels[plate_state]}")
                    else:
                        label = bar_label
                    rows.append((
                        plate.name, str(index + 1), node_name, vertices[(index + 1) % len(vertices)],
                        label, "; ".join(supports) or "—",
                    ))
            note = (
                "Vinculações por aresta nas interfaces com barras ou outras placas. "
                "Bordas sem elemento de contorno são apresentadas como livres. BR: barra rígida."
            )
        table = _table(title, headers, columns, rows, note)
        if table:
            output.append(table)
    return "\n".join(output)
