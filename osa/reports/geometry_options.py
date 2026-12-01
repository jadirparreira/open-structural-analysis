"""Opções compartilhadas das vistas do capítulo Geometria."""

GEOMETRY_VIEWS = (
    ("isometric", "Isométrica", "iso_se", "ISO-SE"),
    ("top", "Superior", "top", "TOP"),
    ("bottom", "Inferior", "bottom", "BOTTOM"),
    ("east", "Leste", "east", "EAST"),
    ("west", "Oeste", "west", "WEST"),
    ("north", "Norte", "north", "NORTH"),
    ("south", "Sul", "south", "SOUTH"),
)
DEFAULT_GEOMETRY_VIEWS = ("isometric", "top")

GEOMETRY_ANNEXES = (
    ("nodes_coordinates", "Lista de nós e coordenadas"),
    ("nodes_restraints", "Lista de nós e restrições"),
    ("members_coordinates", "Lista de barras e coordenadas"),
    ("members_connections", "Lista de barras e vinculações"),
    ("plates_coordinates", "Lista de placas e coordenadas"),
    ("plates_restraints", "Lista de placas e restrições"),
    ("plates_connections", "Lista de placas e vinculações"),
)
