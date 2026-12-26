"""Build the Berlin test fixture of the hourly climatology (stage W3-F3) from a saved Open-Meteo archive answer.

Usage (the core venv; the answer is never committed, only the statistics are):

    .venv-core\\Scripts\\python.exe tools\\build_climate_fixture.py <archive answer .json> tests\\core\\data\\berlin_hourly_climatology.json.gz

The answer is the Open-Meteo historical weather API for the public location Berlin (latitude 52.52, longitude 13.41),
2016-01-01 to 2025-12-31, ``hourly=temperature_2m,shortwave_radiation,direct_normal_irradiance,diffuse_radiation``,
``timezone=GMT``. Weather data by Open-Meteo.com, licensed CC BY 4.0. The statistics use the developer defaults of the
climate check (window +-7 days, 10th percentile of temperature and radiation for the cold day).
"""

from __future__ import annotations

import gzip
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PKG = ROOT / "custom_components"
sys.path.insert(0, str(ROOT))
_namespace = types.ModuleType("custom_components")
_namespace.__path__ = [str(_PKG)]
_package = types.ModuleType("custom_components.hydroponics_manager")
_package.__path__ = [str(_PKG / "hydroponics_manager")]
sys.modules["custom_components"] = _namespace
sys.modules["custom_components.hydroponics_manager"] = _package

from custom_components.hydroponics_manager.core.climate_check import CLIMATE_DEFAULTS  # noqa: E402
from custom_components.hydroponics_manager.core.climate_model import HourlySeries, build_hourly_climatology  # noqa: E402

META = {
    "location": "Berlin, public location (latitude 52.52, longitude 13.41); not the owner's site",
    "source": "https://archive-api.open-meteo.com/v1/archive (ERA5 reanalysis), hourly, timezone GMT",
    "variables": "temperature_2m, shortwave_radiation, direct_normal_irradiance, diffuse_radiation",
    "attribution": "Weather data by Open-Meteo.com, licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
    "builder": "tools/build_climate_fixture.py",
}


def main(source: str, target: str) -> None:
    """Read the answer, build the statistics and write them gzipped with the meta data."""
    hourly = json.loads(Path(source).read_text(encoding="utf-8"))["hourly"]
    series = HourlySeries.from_hourly(hourly)
    s = CLIMATE_DEFAULTS
    clim = build_hourly_climatology(series, s.window_days, s.cold_percentile, s.radiation_percentile).value
    if clim is None:
        msg = "too few values"
        raise SystemExit(msg)
    document = {"meta": META, "statistics": clim.to_compact()}
    with gzip.open(target, "wt", encoding="utf-8") as handle:
        json.dump(document, handle, separators=(",", ":"))
    print(target, Path(target).stat().st_size, "bytes")  # noqa: T201


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
