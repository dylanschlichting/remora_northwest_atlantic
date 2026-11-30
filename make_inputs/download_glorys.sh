
#!/bin/bash

set -euo pipefail

# ==================================================
# Configuration
# ==================================================

YEAR=2011

OUTDIR="/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/GLORYS_${YEAR}"

DAILY_DIR="${OUTDIR}/daily"
MONTHLY_DIR="${OUTDIR}/monthly"

mkdir -p "${DAILY_DIR}" "${MONTHLY_DIR}"

DAILY_ID="cmems_mod_glo_phy_my_0.083deg_P1D-m"
MONTHLY_ID="cmems_mod_glo_phy_my_0.083deg_P1M-m"

VARS=(
    --variable thetao
    --variable so
    --variable uo
    --variable vo
    --variable zos
)

# Geographic bounds
BOUNDS=(
    --minimum-longitude -86
    --maximum-longitude -40
    --minimum-latitude 25
    --maximum-latitude 64
)

# ==================================================
# 1. Daily GLORYS: BRY
#    Download one day at a time
# ==================================================

echo "Starting daily GLORYS download for ${YEAR}..."

for month in $(seq -w 9 12); do

    # Number of days in each month
    days_in_month=$(cal "${month}" "${YEAR}" | awk 'NF {day=$NF} END {print day}')

    for day in $(seq -w 1 "${days_in_month}"); do

        DATE="${YEAR}-${month}-${day}"
        FILENAME="GLORYS_daily_${DATE}.nc"
        OUTFILE="${DAILY_DIR}/${FILENAME}"

        if [[ -s "${OUTFILE}" ]]; then
            echo "Skipping existing file: ${FILENAME}"
            continue
        fi

        echo ""
        echo "Downloading ${DATE}..."

        copernicusmarine subset \
            --dataset-id "${DAILY_ID}" \
            "${VARS[@]}" \
            --start-datetime "${DATE}T00:00:00" \
            --end-datetime "${DATE}T23:59:59" \
            "${BOUNDS[@]}" \
            --output-directory "${DAILY_DIR}" \
            --output-filename "${FILENAME}"

        echo "Completed ${DATE}"

    done
done

echo ""
echo "Daily GLORYS download complete."

echo ""
echo "=========================================="
echo "GLORYS ${YEAR} downloads finished."
echo "=========================================="

echo "Daily files:"
ls -lh "${DAILY_DIR}"

echo ""
echo "Monthly files:"
ls -lh "${MONTHLY_DIR}"
