
#!/bin/bash

set -euo pipefail

# ==================================================
# Configuration
# ==================================================

YEAR=2012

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
# 2. Monthly GLORYS: CLM
#    Download one month at a time
# ==================================================

echo ""
echo "Starting monthly GLORYS download for ${YEAR}..."

for month in $(seq -w 1 12); do

    FILENAME="GLORYS_monthly_${YEAR}_${month}.nc"
    OUTFILE="${MONTHLY_DIR}/${FILENAME}"

    if [[ -s "${OUTFILE}" ]]; then
        echo "Skipping existing file: ${FILENAME}"
        continue
    fi

    # First and last day of month
    START_DATE="${YEAR}-${month}-01"
    END_DAY=$(cal "${month}" "${YEAR}" | awk 'NF {day=$NF} END {print day}')
    END_DATE="${YEAR}-${month}-${END_DAY}"

    echo ""
    echo "Downloading monthly GLORYS for ${YEAR}-${month}..."

    copernicusmarine subset \
        --dataset-id "${MONTHLY_ID}" \
        "${VARS[@]}" \
        --start-datetime "${START_DATE}T00:00:00" \
        --end-datetime "${END_DATE}T23:59:59" \
        "${BOUNDS[@]}" \
        --output-directory "${MONTHLY_DIR}" \
        --output-filename "${FILENAME}"

    echo "Completed ${YEAR}-${month}"

done

echo ""
echo "=========================================="
echo "GLORYS ${YEAR} downloads finished."
echo "=========================================="

echo "Daily files:"
ls -lh "${DAILY_DIR}"

echo ""
echo "Monthly files:"
ls -lh "${MONTHLY_DIR}"
