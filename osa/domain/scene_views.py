"""Elementos e nós visíveis em uma vista, sem alterar os dados estruturais."""


def visible_node_names(model, hidden_members=(), hidden_rigid_bars=(), hidden_plates=()) -> set[str]:
    connected, visible = set(), set()
    for elements, hidden in ((model.bars, hidden_members), (model.rigid_bars, hidden_rigid_bars)):
        for name, element in elements.items():
            endpoints = (element.start_node, element.end_node)
            connected.update(endpoints)
            if name not in hidden:
                visible.update(endpoints)
    coordinate_nodes = {}
    for name, node in model.nodes.items():
        coordinate_nodes.setdefault((node.x, node.y, node.z), set()).add(name)
    for name, plate in model.plates.items():
        vertices = set(plate.vertex_nodes)
        for point in plate.contour:
            vertices.update(coordinate_nodes.get(tuple(point), ()))
        connected.update(vertices)
        if name not in hidden_plates:
            visible.update(vertices)
    return set(model.nodes).difference(connected).union(visible)
