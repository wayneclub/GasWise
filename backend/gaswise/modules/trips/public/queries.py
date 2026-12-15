"""Provider routing interface."""

from typing import Protocol


class RouteProviderPort[Point, Result](Protocol):
    async def route(self, origin: Point, destination: Point, via: Point | None = None) -> Result: ...
