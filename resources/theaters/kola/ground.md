# Kola ground movement

Ground Movement uses `ground.wkb.xz` for routes, stock access and reserve formation.
The general placement map excludes large stretches of forest and simplifies the
coast, including several airfields. Other features still use `landmap.p`.

The mask is a campaign-scale approximation, not the simulator's road network.
It uses a 200 m grid, filters isolated patches smaller than 2 km² and simplifies
outlines by one cell. Small lakes, streams and narrow shorelines may differ from
DCS. The game reads the compressed WKB locally. To regenerate it, install
`rasterio` in a development environment and run
`python -m resources.tools.kola_ground_mask` from the repository root.

Derived from [ESA WorldCover 10 m 2021 v200](https://doi.org/10.5281/zenodo.7254221)
by Zanaga et al. (2022), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The import reprojects and simplifies the land cover classes into a binary mask.

© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021)
processed by ESA WorldCover consortium.
