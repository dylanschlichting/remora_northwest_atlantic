#!/usr/bin/env python3
"""Download daily mean St. Lawrence River discharge from Canadian HYDAT.

Uses the ECCC/Water Survey of Canada station SAINT-LAURENT (FLEUVE) A
LASALLE (station 02OA016), which has daily mean discharge records for the
configured dates. This intentionally downloads one station only; it does not
use a model-grid bounding box or fetch water-level, temperature, or other-river
records.

Example:
    python download_wsc_rivers.py --start 2011-09-01 --end 2012-12-31
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_OUTPUT_DIR = Path(
    "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river"
)
DEFAULT_STATION_NUMBER = "02OA016"
HYDAT_ITEMS_URL = (
    "https://api.weather.gc.ca/collections/hydrometric-daily-mean/items"
)
PAGE_SIZE = 1000
USER_AGENT = "make_inputs Canadian St. Lawrence discharge downloader"
OUTPUT_COLUMNS = [
    "station_number",
    "station_name",
    "province_territory",
    "date",
    "discharge_m3_s",
    "discharge_symbol",
    "longitude",
    "latitude",
]


def api_json(url: str) -> dict:
    """Fetch one JSON API page and report HTTP/network errors clearly."""
    request = Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/geo+json"},
    )
    try:
        with urlopen(request, timeout=120) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"WSC HYDAT API request failed: {exc}") from exc


def download_daily_discharge(
    station_number: str,
    start: date,
    end: date,
) -> tuple[list[dict[str, str]], int]:
    """Download daily discharge for exactly one WSC station and date range."""
    params = {
        "f": "json",
        "STATION_NUMBER": station_number,
        "datetime": f"{start.isoformat()}/{end.isoformat()}",
        "limit": str(PAGE_SIZE),
    }
    next_url = f"{HYDAT_ITEMS_URL}?{urlencode(params)}"
    rows: list[dict[str, str]] = []
    matched: int | None = None

    while next_url:
        payload = api_json(next_url)
        if payload.get("type") != "FeatureCollection":
            raise ValueError("WSC API response was not a GeoJSON FeatureCollection")
        if matched is None:
            matched = int(payload.get("numberMatched", 0))

        for feature in payload.get("features", []):
            props = feature.get("properties") or {}
            returned_station = str(props.get("STATION_NUMBER") or "").strip()
            if returned_station != station_number:
                raise ValueError(
                    "WSC API returned an unexpected station: "
                    f"{returned_station!r} (requested {station_number})"
                )

            geometry = feature.get("geometry") or {}
            coordinates = geometry.get("coordinates") or ["", ""]
            rows.append(
                {
                    "station_number": returned_station,
                    "station_name": str(props.get("STATION_NAME") or ""),
                    "province_territory": str(
                        props.get("PROV_TERR_STATE_LOC") or ""
                    ),
                    "date": str(props.get("DATE") or ""),
                    "discharge_m3_s": _csv_value(props.get("DISCHARGE")),
                    "discharge_symbol": str(
                        props.get("DISCHARGE_SYMBOL_EN") or ""
                    ),
                    "longitude": _csv_value(
                        coordinates[0] if len(coordinates) > 0 else None
                    ),
                    "latitude": _csv_value(
                        coordinates[1] if len(coordinates) > 1 else None
                    ),
                }
            )

        next_url = next(
            (
                link["href"]
                for link in payload.get("links", [])
                if link.get("rel") == "next" and link.get("href")
            ),
            "",
        )

    rows.sort(key=lambda row: row["date"])
    return rows, matched or 0


def _csv_value(value: object) -> str:
    return "" if value is None else str(value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start", default="2011-09-01", help="First date, YYYY-MM-DD")
    parser.add_argument("--end", default="2012-12-31", help="Last date, YYYY-MM-DD")
    parser.add_argument(
        "--station-number",
        default=DEFAULT_STATION_NUMBER,
        help="WSC station number (default: 02OA016, St. Lawrence River at LaSalle)",
    )
    args = parser.parse_args()

    try:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    except ValueError as exc:
        parser.error(f"dates must use YYYY-MM-DD format: {exc}")
    if end < start:
        parser.error("--end must be on or after --start")

    rows, number_matched = download_daily_discharge(
        args.station_number, start, end
    )
    if not rows:
        raise SystemExit(
            f"No daily discharge rows found for WSC station {args.station_number} "
            f"between {start} and {end}."
        )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    date_tag = f"{start:%Y%m%d}_{end:%Y%m%d}"
    output_path = args.output_dir / (
        f"wsc_st_lawrence_discharge_{args.station_number}_{date_tag}.csv"
    )
    with output_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    logging.info(
        "Saved %d daily discharge rows (API matched %d) for station %s to %s",
        len(rows),
        number_matched,
        args.station_number,
        output_path,
    )
    logging.info("Discharge units: m3/s (WSC HYDAT daily mean)")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    main()
