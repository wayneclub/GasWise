"""Great-circle distances between geographic points."""

import math


def distance_meters(a, b):
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    )
    return 6371000 * 2 * math.asin(math.sqrt(min(1, h)))
