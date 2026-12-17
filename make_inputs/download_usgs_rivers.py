import os
import time
import dataretrieval.nwis as nwis
import pandas as pd

# Target output directory
OUTPUT_DIR = "/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/river"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# US East Coast states (Maine to Florida)
east_coast_states = [
    "ME", "NH", "MA", "RI", "CT", "NY", "NJ",
    "DE", "MD", "VA", "NC", "SC", "GA", "FL"
]

# USGS Parameter Codes:
# '00060' = Discharge (cubic feet per second)
# '00010' = Water temperature (degrees Celsius)
params = ["00060", "00010"]

# Downstream gauges needed to represent the major Chesapeake Bay tributaries.
# Keep these in the downloaded catalog even if the state query or parameter
# availability changes; the forcing builder can use GLORYS temperature when a
# gauge only publishes discharge.
CHESAPEAKE_SITES = [
    "01578310",  # Susquehanna River at Conowingo
    "01646500",  # Potomac River near Washington
    "02037500",  # James River near Richmond
    "01668000",  # Rappahannock River near Fredericksburg
    "01594440",  # Patuxent River near Bowie
    "01491000",  # Choptank River near Greensboro
    "01487000",  # Nanticoke River near Bridgeville
    "01673000",  # Pamunkey River near Hanover
    "01674500",  # Mattaponi River near Beulahville
]

START_DATE = "2011-09-01"
END_DATE = "2012-12-31"

all_sites = []

print(f"Fetching active East Coast gauges for {START_DATE} to {END_DATE}...")
for state in east_coast_states:
    try:
        sites, _ = nwis.what_sites(
            stateCd=state,
            parameterCd=params,
            siteType="ST",
            hasDataTypeCd="dv",
            startDt=START_DATE,
            endDt=END_DATE
        )
        sites["state"] = state
        all_sites.append(sites)
        print(f"  {state}: Found {len(sites)} active gauges in 2012")
    except Exception as e:
        print(f"  {state}: No data or error ({e})")

# Combine and save the 2012 master station list
sites_df = pd.concat(all_sites, ignore_index=True).drop_duplicates(subset=["site_no"])
# The normal state/parameter search should find these sites. Query site metadata
# explicitly for any that it missed so the discharge download cannot silently
# omit a major Chesapeake tributary.
missing_bay_sites = sorted(set(CHESAPEAKE_SITES) - set(sites_df["site_no"].astype(str)))
if missing_bay_sites:
    extra_sites, _ = nwis.get_info(sites=missing_bay_sites)
    if not extra_sites.empty:
        sites_df = pd.concat([sites_df, extra_sites], ignore_index=True)
        sites_df = sites_df.drop_duplicates(subset=["site_no"])
    still_missing = set(CHESAPEAKE_SITES) - set(sites_df["site_no"].astype(str))
    if still_missing:
        raise RuntimeError(
            "Could not retrieve metadata for required Chesapeake gauges: "
            + ", ".join(sorted(still_missing))
        )
sites_path = os.path.join(OUTPUT_DIR, "usgs_east_coast_gauges_2012.csv")
sites_df.to_csv(sites_path, index=False)
print(f"\nSaved {len(sites_df)} unique stations to '{sites_path}'.")

# Download 2012 daily time-series data in batches of 50 stations
site_ids = sorted(set(sites_df["site_no"].astype(str)) | set(CHESAPEAKE_SITES))
batch_size = 50
all_timeseries = []

print(f"\nDownloading 2011-2012 daily data in batches of {batch_size}...")
for i in range(0, len(site_ids), batch_size):
    batch = site_ids[i:i + batch_size]
    try:
        df_batch, _ = nwis.get_dv(
            sites=batch,
            parameterCd=params,
            start=START_DATE,
            end=END_DATE
        )
        all_timeseries.append(df_batch)
        print(f"  Downloaded batch {i // batch_size + 1} ({len(batch)} stations)")
        time.sleep(0.5)
    except Exception as e:
        print(f"  Error on batch {i // batch_size + 1}: {e}")

# Combine all batches and save to a single CSV
if all_timeseries:
    full_2012_df = pd.concat(all_timeseries)
    # Query discharge independently for the principal Chesapeake tributaries.
    # Some of these gauges have daily flow but no daily water-temperature data,
    # and requesting both parameters together can omit their flow records.
    bay_flow, _ = nwis.get_dv(
        sites=CHESAPEAKE_SITES,
        parameterCd=["00060"],
        start=START_DATE,
        end=END_DATE,
    )
    if not bay_flow.empty:
        full_2012_df = pd.concat([full_2012_df, bay_flow])
        full_2012_df = (
            full_2012_df.reset_index()
            .groupby(["site_no", "datetime"], as_index=False)
            .mean(numeric_only=True)
            .set_index(["site_no", "datetime"])
        )
    ts_path = os.path.join(OUTPUT_DIR, "usgs_east_coast_timeseries_2012.csv")
    full_2012_df.to_csv(ts_path)
    print(f"\nSuccess! Saved all 2011-2012 data to '{ts_path}'.")
