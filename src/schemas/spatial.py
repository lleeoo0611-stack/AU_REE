"""2D GeoJSON geometries in EPSG:7844. Topology and projection checks belong to GIS."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ._base import StrictModel

Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Position = tuple[Longitude, Latitude]
Line = Annotated[list[Position], Field(min_length=2)]
Ring = Annotated[list[Position], Field(min_length=4)]
Surface = Annotated[list[Ring], Field(min_length=1)]


def _validate_surface(surface: Surface) -> None:
    for ring in surface:
        if ring[0] != ring[-1] or len(set(ring)) < 3:
            raise ValueError("polygon rings must close and contain three distinct positions")


class Point(StrictModel):
    type: Literal["Point"]
    coordinates: Position


class LineString(StrictModel):
    type: Literal["LineString"]
    coordinates: Line


class MultiLineString(StrictModel):
    type: Literal["MultiLineString"]
    coordinates: list[Line] = Field(min_length=1)


class Polygon(StrictModel):
    type: Literal["Polygon"]
    coordinates: Surface

    @model_validator(mode="after")
    def closed(self) -> Self:
        _validate_surface(self.coordinates)
        return self


class MultiPolygon(StrictModel):
    type: Literal["MultiPolygon"]
    coordinates: list[Surface] = Field(min_length=1)

    @model_validator(mode="after")
    def closed(self) -> Self:
        for surface in self.coordinates:
            _validate_surface(surface)
        return self


Area = Annotated[Polygon | MultiPolygon, Field(discriminator="type")]
Location = Annotated[Point | Polygon | MultiPolygon, Field(discriminator="type")]
Geometry = Annotated[
    Point | LineString | MultiLineString | Polygon | MultiPolygon, Field(discriminator="type")
]
