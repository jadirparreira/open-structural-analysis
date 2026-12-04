"""Route report callouts in display coordinates, with clearance around obstacles."""

import numpy as np


def segment_intersects_box(first, second, box):
    """Liang–Barsky segment/rectangle intersection."""
    dx, dy = second - first
    low, high = 0.0, 1.0
    for p, q in ((-dx, first[0] - box.x0), (dx, box.x1 - first[0]),
                 (-dy, first[1] - box.y0), (dy, box.y1 - first[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            low = max(low, ratio)
        else:
            high = min(high, ratio)
        if low > high:
            return False
    return True


def _cross(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def _point_segment_distance(point, first, second):
    delta = second - first
    square = float(delta @ delta)
    ratio = float((point - first) @ delta) / square if square > 1e-12 else 0.0
    return float(np.linalg.norm(point - (first + np.clip(ratio, 0, 1) * delta)))


def segments_conflict(a, b, c, d, clearance=2.5):
    """Reject crossings and near overlaps; allow distinct rays at a shared origin."""
    ab, cd = b - a, d - c
    if np.linalg.norm(a - c) < clearance:
        a = a + ab / max(np.linalg.norm(ab), 1e-9) * min(4, np.linalg.norm(ab) * 0.4)
        c = c + cd / max(np.linalg.norm(cd), 1e-9) * min(4, np.linalg.norm(cd) * 0.4)
        ab, cd = b - a, d - c
    if np.linalg.norm(a - c) < 1e-6:
        product = float(np.linalg.norm(ab) * np.linalg.norm(cd))
        if product > 1e-9 and (abs(_cross(ab, cd)) / product > 0.2 or float(ab @ cd) < 0):
            return False
    # Fast rejection before testing the exact distance between segments.
    if np.any(np.maximum(a, b) + clearance < np.minimum(c, d)) or np.any(
        np.maximum(c, d) + clearance < np.minimum(a, b)
    ):
        return False
    denominator = _cross(ab, cd)
    if abs(denominator) > 1e-12:
        t = _cross(c - a, cd) / denominator
        u = _cross(c - a, ab) / denominator
        if 0 <= t <= 1 and 0 <= u <= 1:
            return True
    return min(_point_segment_distance(a, c, d), _point_segment_distance(b, c, d),
               _point_segment_distance(c, a, b), _point_segment_distance(d, a, b)) < clearance


def _box_hits(starts, ends, boxes, *, paired=False):
    """All segment/rectangle intersections, including parallel segments."""
    starts, ends = starts[:, None, :], ends[:, None, :]
    delta = ends - starts
    parallel = np.abs(delta) < 1e-10
    safe_delta = np.where(parallel, 1, delta)
    low = boxes[:, None, :2] if paired else boxes[None, :, :2]
    high = boxes[:, None, 2:] if paired else boxes[None, :, 2:]
    first = (low - starts) / safe_delta
    second = (high - starts) / safe_delta
    near, far = np.minimum(first, second), np.maximum(first, second)
    inside = (starts >= low) & (starts <= high)
    near = np.where(parallel, np.where(inside, -np.inf, np.inf), near)
    far = np.where(parallel, np.where(inside, np.inf, -np.inf), far)
    return np.maximum(near.max(axis=2), 0) <= np.minimum(far.min(axis=2), 1)


def _line_conflicts(a, b, c, d):
    """Pairwise crossings and clearance for straight indicator lines."""
    a, b, c, d = a[:, None, :], b[:, None, :], c[None, :, :], d[None, :, :]
    # Nearby projected application points share a tiny attachment zone. Judge
    # clearance after leaving that zone; do not penalize their origins forever.
    close_origins = ((a - c) ** 2).sum(axis=2) < 2.5 ** 2
    ab_length = np.linalg.norm(b - a, axis=2, keepdims=True)
    cd_length = np.linalg.norm(d - c, axis=2, keepdims=True)
    a = a + close_origins[..., None] * (b - a) / np.maximum(ab_length, 1e-9) * np.minimum(4, ab_length * 0.4)
    c = c + close_origins[..., None] * (d - c) / np.maximum(cd_length, 1e-9) * np.minimum(4, cd_length * 0.4)
    ab, cd, ac = b - a, d - c, c - a

    def cross(x, y):
        return x[..., 0] * y[..., 1] - x[..., 1] * y[..., 0]

    denominator = cross(ab, cd)
    safe = np.where(np.abs(denominator) > 1e-10, denominator, 1)
    t, u = cross(ac, cd) / safe, cross(ac, ab) / safe
    intersects = (np.abs(denominator) > 1e-10) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)

    def point_distance(point, first, last):
        vector = last - first
        square = (vector * vector).sum(axis=2)
        ratio = ((point - first) * vector).sum(axis=2) / np.maximum(square, 1e-12)
        difference = point - first - np.clip(ratio, 0, 1)[..., None] * vector
        return (difference * difference).sum(axis=2)

    close = np.minimum.reduce((point_distance(a, c, d), point_distance(b, c, d),
                               point_distance(c, a, b), point_distance(d, a, b))) < 2.5 ** 2
    product = np.sqrt((ab * ab).sum(axis=2) * (cd * cd).sum(axis=2))
    shared = ((ac * ac).sum(axis=2) < 1e-12) & (
        (np.abs(denominator) > 0.2 * product) | ((ab * cd).sum(axis=2) < 0)
    )
    return (intersects | close) & ~shared


def place_callouts(anchors, sizes, bounds, segments, polygons, *, allow_bend=True):
    """Jointly position labels with straight or single-bend indicator lines.

    Start with a straight-line solution, then allow a short horizontal terminal
    segment when it improves the arrangement. Text overlap has the highest
    priority; retain the best layout even if some crossings are unavoidable.
    """
    from matplotlib.path import Path

    anchors, sizes = np.asarray(anchors), np.asarray(sizes)
    if not len(anchors):
        return [], (0., 0., 0., 0., 0.)
    segments = np.asarray(segments).reshape((-1, 2, 2))
    geometry = np.vstack([*segments, *polygons]) if len(segments) or polygons else anchors
    center = geometry.mean(axis=0)
    preferred = anchors - center
    preferred /= np.maximum(np.linalg.norm(preferred, axis=1, keepdims=True), 1e-9)
    preferred[np.linalg.norm(preferred, axis=1) < 1e-9] = (0, 1)
    angles = np.linspace(0, 2 * np.pi, 24, endpoint=False)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    distances = np.r_[np.arange(20, 261, 12), 290, 330, 380, 440, 520]
    offsets = (distances[:, None, None] * directions[None, :, :]).reshape((-1, 2))
    pools, boxes, tips, unaries = [], [], [], []
    for index, (anchor, size) in enumerate(zip(anchors, sizes)):
        half = size / 2 + 2
        low, high = np.array((bounds.x0, bounds.y0)) + half, np.array((bounds.x1, bounds.y1)) - half
        middle = (low + high) / 2
        low, high = np.minimum(low, middle), np.maximum(high, middle)
        points = np.unique(np.round(np.clip(anchor + offsets, low, high), 4), axis=0)
        candidates = np.column_stack((points - half, points + half))
        delta = points - anchor
        length = np.linalg.norm(delta, axis=1)
        # Clip the ray toward the label center at its border. Clamping each
        # coordinate separately can make a rightward label's leader point down.
        ratio = np.min(half / np.maximum(np.abs(delta), 1e-9), axis=1)
        endpoints = points - delta * np.minimum(ratio, 1)[:, None]
        outside = ((delta @ preferred[index]) >= -1e-6) & (ratio < 1)
        if np.any(outside):
            points, candidates, endpoints, delta, length = (
                array[outside] for array in (points, candidates, endpoints, delta, length)
            )
        straight = np.stack((np.broadcast_to(anchor, endpoints.shape), endpoints, endpoints), axis=1)
        variants = [straight]
        for tail in (8., 16.) if allow_bend else ():
            endpoint = np.column_stack((np.where(anchor[0] < points[:, 0], candidates[:, 0], candidates[:, 2]), points[:, 1]))
            elbow = endpoint + np.column_stack((np.where(anchor[0] < points[:, 0], -tail, tail), np.zeros(len(points))))
            variants.append(np.stack((np.broadcast_to(anchor, endpoints.shape), elbow, endpoint), axis=1))
        routes = np.concatenate(variants)
        points = np.tile(points, (len(variants), 1))
        candidates = np.tile(candidates, (len(variants), 1))
        delta = np.tile(delta, (len(variants), 1))
        length = np.tile(length, len(variants))
        first_direction = routes[:, 1] - anchor
        valid = (first_direction @ preferred[index] >= -1e-6)
        inset = candidates + np.array((0.5, 0.5, -0.5, -0.5))
        valid &= ~_box_hits(routes[:, 0], routes[:, 1], inset, paired=True)[:, 0]
        if not np.any(valid):
            # Exceptionally dense drawings must still retain every value.
            valid[:len(endpoints)] = True
        # Only the last terminal point touches the padded text boundary.
        points, candidates, delta, length, routes = (array[valid] for array in (points, candidates, delta, length, routes))
        preference = length + 60 * (1 - delta @ preferred[index] / np.maximum(length, 1e-9))
        path_lengths = np.linalg.norm(np.diff(routes, axis=1), axis=2).sum(axis=1)
        bends = np.linalg.norm(routes[:, 2] - routes[:, 1], axis=1) > 1e-6
        preference += path_lengths - length + bends * 6
        source_hits = ((anchors[None, :, :] >= candidates[:, None, :2])
                       & (anchors[None, :, :] <= candidates[:, None, 2:])).all(axis=2).sum(axis=1)
        # Load arrows can contribute thousands of strokes. Count in chunks to
        # avoid allocating a large segment-by-candidate matrix for every label.
        model_hits = np.zeros(len(candidates), dtype=int)
        for start in range(0, len(segments), 128):
            part = segments[start:start + 128]
            model_hits += _box_hits(part[:, 0], part[:, 1], candidates).sum(axis=0)
        for polygon in polygons:
            path = Path(polygon)
            model_hits += path.contains_points(points).astype(int)
        # Source symbols remain visible, but text/leader conflicts take priority.
        unary = np.column_stack((source_hits + model_hits, preference))
        pools.append(points)
        boxes.append(candidates)
        tips.append(routes)
        unaries.append(unary)

    count = len(anchors)

    def scores(index, selection, active):
        others = np.array([item for item in active if item != index], dtype=int)
        candidate = boxes[index]
        if not len(others):
            return np.column_stack((np.zeros((len(candidate), 3)), unaries[index]))
        previous = np.array([boxes[item][selection[item]] for item in others])
        overlap = np.maximum(0, np.minimum(candidate[:, None, 2:], previous[None, :, 2:])
                             - np.maximum(candidate[:, None, :2], previous[None, :, :2])).prod(axis=2).sum(axis=1)
        own_routes = tips[index]
        other_routes = np.array([tips[item][selection[item]] for item in others])
        own_hits = np.zeros((len(candidate), len(others)), dtype=bool)
        other_hits = np.zeros((len(others), len(candidate)), dtype=bool)
        conflicts = np.zeros((len(candidate), len(others)), dtype=bool)
        for first in range(2):
            a, b = own_routes[:, first], own_routes[:, first + 1]
            own_valid = np.linalg.norm(b - a, axis=1) > 1e-6
            if not np.any(own_valid):
                continue
            own_hits |= _box_hits(a, b, previous) & own_valid[:, None]
            for second in range(2):
                c, d = other_routes[:, second], other_routes[:, second + 1]
                other_valid = np.linalg.norm(d - c, axis=1) > 1e-6
                if not np.any(other_valid):
                    continue
                conflicts |= _line_conflicts(a, b, c, d) & own_valid[:, None] & other_valid[None, :]
            c, d = other_routes[:, first], other_routes[:, first + 1]
            other_valid = np.linalg.norm(d - c, axis=1) > 1e-6
            other_hits |= _box_hits(c, d, candidate) & other_valid[:, None]
        text_hits = own_hits.sum(axis=1) + other_hits.sum(axis=0)
        crossing = conflicts.sum(axis=1)
        return np.column_stack((overlap, text_hits, crossing, unaries[index]))

    def quality(selection):
        values = np.array([scores(index, selection, range(count))[selection[index]] for index in range(count)])
        return tuple(values.sum(axis=0))

    seed = None
    if allow_bend:
        initial, _ = place_callouts(anchors, sizes, bounds, segments, polygons, allow_bend=False)
        seed = []
        for index, (point, _route) in enumerate(initial):
            distance = np.linalg.norm(pools[index] - point, axis=1)
            distance += (np.linalg.norm(tips[index][:, 2] - tips[index][:, 1], axis=1) > 1e-6) * 10000
            seed.append(int(np.argmin(distance)))
    rng = np.random.default_rng(0)
    exterior = np.argsort(-np.linalg.norm(anchors - center, axis=1))
    best, best_quality = None, None
    # Larger sets already have a jointly optimized straight seed. Bound the
    # extra bend search instead of repeating long searches after text is clear.
    restarts = (2 if allow_bend else 4) if count > 20 else (4 if allow_bend else 8)
    sweeps = 8 if count > 20 else (16 if allow_bend else 24)
    for restart in range(restarts):
        order = exterior if restart == 0 else exterior[::-1] if restart == 1 else rng.permutation(count)
        seeded = restart == 0 and seed is not None
        selection = np.array(seed, dtype=int) if seeded else np.zeros(count, dtype=int)
        if not seeded:
            active = []
            for index in order:
                cost = scores(index, selection, active)
                selection[index] = np.lexsort(cost[:, ::-1].T)[0]
                active.append(index)
        for sweep in range(sweeps):
            changed = False
            for index in order if sweep % 2 == 0 else order[::-1]:
                cost = scores(index, selection, range(count))
                choice = np.lexsort(cost[:, ::-1].T)[0]
                changed |= choice != selection[index]
                selection[index] = choice
            current = quality(selection)
            if best_quality is None or current < best_quality:
                best, best_quality = selection.copy(), current
            if not changed:
                break
        if (allow_bend or count > 20) and best_quality[:3] == (0, 0, 0):
            break
        if not allow_bend and restart >= 3 and best_quality[:4] == (0, 0, 0, 0):
            break
    result = []
    for index, choice in enumerate(best):
        route = tips[index][choice]
        if np.linalg.norm(route[2] - route[1]) < 1e-6:
            route = route[:2]
        result.append((pools[index][choice], route))
    return result, best_quality
