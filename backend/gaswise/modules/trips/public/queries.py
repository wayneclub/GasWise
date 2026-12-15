"""Provider routing interface."""

from typing import Protocol

from gaswise.modules.trips.domain.route_estimates import estimate_route as estimate_route


class RouteProviderPort[Point, Result](Protocol):
    async def route(self, origin: Point, destination: Point, via: Point | None = None) -> Result: ...
