# Ground movement maps and live map coastlines

Each theater's `ground.wkb.xz` contains an LZMA-compressed WKB MultiPolygon
in DCS coordinates (northing, easting). Ground routes, stock access, reserve
formation and the destination overlay share this map. Other features still use
the placement map in `landmap.p`. The masks are read locally when needed and
are independent of campaign saves.

The outlines approximate terrain at campaign scale. Coastlines and lakes can
differ from DCS, especially on historical maps. Narrow waterways and small
islands may be omitted. An authored campaign road can cross water. The
off-road planner cannot infer bridges or ferry links between islands.

## Airfields

Ground destinations and reserve formations stay at least 300 m from runway
centerlines, including airports outside the campaign's control points. Runway
endpoints use the shipped airport geometry and its DCS imagery offsets. Where
endpoint data is missing, each nominal runway axis has a 7 km protected corridor.
These are approximate clearances, not DCS's native pavement polygons.

Base deliveries use a clear handoff near the base instead of its airport marker.
Existing base-delivery orders are rerouted from their current position when their
old handoff lies on a runway. GPS orders on runways are rejected. Routes can cross
a runway, but a turn whose distance budget would end inside its clearance stops
before the crossing. Mission routes and campaign advancement use the same stop.

## Live map coastlines

The **Coastlines** background uses a separate `coastlines.wkb.xz` file for each
theater. It uses the data sources below, retaining ice as land and preserving
lake and island outlines. Placement restrictions do not affect the display.
The map uses a 500 m simplification tolerance where possible. If that would
put an airfield in the water, the generator tries 250 m and then keeps the
original outline. The separate layer has no effect on unit placement or routes.

## Regenerating the masks

Install rasterio in a development environment with the project's dependencies.
From the repository root, run `python -m resources.tools.ground_masks` for all
theaters, or pass one theater directory name, e.g.
`python -m resources.tools.ground_masks "persian gulf"`. Only regeneration
requires network access. The importer validates the geometry and all airport
centers before writing each file.

Use `python -m resources.tools.ground_masks --coastlines` to rebuild only the
live map files. The same optional theater argument works with this flag.

## Data sources

Most theaters use [ESA WorldCover 10 m 2021 v200](https://doi.org/10.5281/zenodo.7254221)
by Zanaga et al. (2022), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The importer reprojects WorldCover to a 200 m grid, excludes water, permanent
ice and missing data, filters isolated patches smaller than 2 km² and
simplifies outlines by one cell. The Caucasus uses a 100 m grid and 50 m
simplification tolerance to preserve wetland shores. The Persian Gulf retains
patches down to 0.4 km² to keep small islands.

© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021)
processed by ESA WorldCover consortium.

WorldCover omits several northern Mariana Islands. This theater uses
[Copernicus GLO-30](https://doi.org/10.5270/ESA-c5d3d65) from the
[public tiles on AWS](https://registry.opendata.aws/copernicus-dem/).
Positive surface elevations define land on a 50 m grid, with a 0.05 km²
minimum patch size and 50 m outline simplification. This method does not
distinguish inland water above sea level.

Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence
and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA;
all rights reserved.
