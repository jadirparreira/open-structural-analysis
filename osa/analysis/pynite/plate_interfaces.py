"""Independent beam and neighboring-plate compatibility at mesh nodes.

Rigid interfaces merge all six DOFs. Hinged interfaces tie only translations
using the same penalty connector as the plate/beam interface. Free interfaces
add no connection. A fixed path through other elements remains a fixed path.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np

from .plate_connections import PlateTranslationLink


def on_segment(point, start, end):
    start, end, point = np.asarray(start), np.asarray(end), np.asarray(point)
    vector = end - start
    length2 = float(vector @ vector)
    if length2 <= 1e-16:
        return False
    ratio = float((point - start) @ vector / length2)
    return -1e-8 <= ratio <= 1 + 1e-8 and np.linalg.norm(point - start - ratio * vector) <= 1e-7


def build_plate_interfaces(source, target, mesh, fixed_supports, spring_stiffness, spring_directions):
    memberships = [set() for _ in mesh.nodes]
    for name, elements in mesh.elements.items():
        for element in elements:
            for index in element:
                memberships[index].add(name)
    edge_data = {}
    for plate in source.plates.values():
        edge_data[plate.name] = [
            (index, start, plate.contour[(index + 1) % len(plate.contour)],
             source.plate_edge_bars(plate.name, index, include_rigid=True),
             source.plate_edge_plates(plate.name, index))
            for index, start in enumerate(plate.contour)
        ]
    members = {**source.bars, **source.rigid_bars}
    member_points = {
        name: tuple(tuple(getattr(source.nodes[node], axis) for axis in 'xyz')
                    for node in (member.start_node, member.end_node))
        for name, member in members.items()
    }
    member_vertices = {node for member in members.values() for node in (member.start_node, member.end_node)}
    rank = {'free': 0, 'supported': 1, 'fixed': 2}
    node_names, beam_names, beam_members = {}, [], []

    def add_node(name, coordinates):
        if name not in target.nodes:
            target.add_node(name, *coordinates)
            target._osa_node_coordinates[name] = coordinates
            fixed_supports[name] = [False] * 6
            spring_stiffness[name] = [0.0] * 6
            spring_directions[name] = [set() for _ in range(6)]

    for index, point in enumerate(mesh.nodes):
        coordinates = tuple(float(value) for value in point)
        plates = sorted(memberships[index])
        structural = next((node.name for node in source.nodes.values()
                           if np.linalg.norm(point - (node.x, node.y, node.z)) <= 1e-8), None)
        at_edges = {name: [edge for edge in edge_data[name] if on_segment(point, edge[1], edge[2])]
                    for name in plates}
        at_bars = {
            name: [(edge[0], bar) for edge in at_edges[name] for bar in edge[3]
                   if on_segment(point, *member_points[bar])]
            for name in plates
        }
        has_beam = structural in member_vertices or any(at_bars.values())
        beam = '__beam__'
        entities = plates + ([beam] if has_beam else [])
        parent = {entity: entity for entity in entities}
        relations = []
        connected_members = set()
        for name in plates:
            states = dict(source.plates[name].edge_connections)
            if at_bars[name]:
                state = max((states.get(edge, 'fixed') for edge, _bar in at_bars[name]), key=rank.get)
                connected_members.update(bar for edge, bar in at_bars[name] if states.get(edge, 'fixed') != 'free')
                relations.append((name, beam, state))
            elif has_beam and structural is not None:
                # Preserve point connections to columns and non-boundary members.
                relations.append((name, beam, 'fixed'))
        for first, second in combinations(plates, 2):
            states = []
            for edge, _a, _b, _bars, neighbors in at_edges[first]:
                for other_name, other_edge in neighbors:
                    if other_name == second and any(row[0] == other_edge for row in at_edges[second]):
                        states.extend((dict(source.plates[first].edge_plate_connections).get(edge, 'fixed'),
                                       dict(source.plates[second].edge_plate_connections).get(other_edge, 'fixed')))
            state = min(states, key=rank.get) if states else 'fixed'
            relations.append((first, second, state))

        def root(entity, parent=parent):
            while parent[entity] != entity:
                parent[entity] = parent[parent[entity]]
                entity = parent[entity]
            return entity

        for first, second, state in relations:
            if state == 'fixed':
                parent[root(second)] = root(first)
        groups = {}
        if has_beam:
            groups[root(beam)] = structural or f'FE::BeamN{index + 1}'
        for name in plates:
            group = root(name)
            if group not in groups:
                groups[group] = (structural if not groups and structural is not None else
                                 f'FE::N{index + 1}' if not groups else f'FE::{name}::N{index + 1}')
            node_name = groups[group]
            add_node(node_name, coordinates)
            node_names[(name, index)] = node_name
            if has_beam and group != root(beam):
                target._osa_disconnected_plate_nodes.add(node_name)
        beam_name = groups[root(beam)] if has_beam else next(iter(groups.values()))
        add_node(beam_name, coordinates)
        # Coincident nodes on the released side must not be picked up by a
        # member's automatic subdivision, including at beam/edge crossings.
        target._osa_disconnected_plate_nodes.update(
            name for name in groups.values() if name != beam_name
        )
        beam_names.append(beam_name)
        beam_members.append(connected_members)
        stiffness = max(source.materials[source.plates[name].material][0]
                        * source.plates[name].thickness_mm / 1000.0 for name in plates) * 1e5
        linked = set()
        for first, second, state in relations:
            a, b = groups[root(first)], groups[root(second)]
            key = tuple(sorted((a, b)))
            if state != 'supported' or a == b or key in linked:
                continue
            linked.add(key)
            link = f'FE::PlateLink{index + 1}::{len(linked)}'
            target.springs[link] = PlateTranslationLink(
                link, target.nodes[a], target.nodes[b], stiffness, target.load_combos,
            )
    target._osa_plate_node_names = node_names
    return node_names, beam_names, beam_members
