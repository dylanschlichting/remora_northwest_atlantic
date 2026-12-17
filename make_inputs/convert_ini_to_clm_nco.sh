#!/bin/bash
set -euo pipefail

INI_DIR=/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/initial_conditions
CLM_DIR=/global/cfs/cdirs/m3780/dylan617/remora_mab/inputs/climatology
NCO_BIN=/global/u2/d/dylan617/miconda3/envs/xroms_new/bin
YEAR=${1:-2011}
REF_EPOCH=$(date -u -d '2000-01-01 00:00:00' +%s)

if [[ ! "$YEAR" =~ ^[0-9]{4}$ ]]; then
  echo "Usage: $0 [four-digit-year]" >&2
  exit 1
fi

mkdir -p "$CLM_DIR"

for tool in ncrcat ncks ncap2 ncatted; do
  [[ -x "$NCO_BIN/$tool" ]] || { echo "Missing NCO tool: $NCO_BIN/$tool" >&2; exit 1; }
done

shopt -s nullglob
ini_files=("$INI_DIR"/ini_"$YEAR"[01][0-9]01.nc)
echo "Found ${#ini_files[@]} initial-condition files"
if (( ${#ini_files[@]} == 0 )); then
  echo "No initial-condition files found for $YEAR in $INI_DIR" >&2
  exit 1
fi

for ini_path in "${ini_files[@]}"; do
  stem=$(basename "$ini_path" .nc)
  year=${stem:4:4}
  month=${stem:8:2}

  if [[ "$month" == "12" ]]; then
    next_year=$((10#$year + 1))
    next_month=01
  else
    next_year=$year
    next_month=$(printf '%02d' $((10#$month + 1)))
  fi

  start_date=$(printf '%04d-%02d-01' "$year" "$((10#$month))")
  end_date=$(printf '%04d-%02d-01' "$next_year" "$((10#$next_month))")
  next_ini="$INI_DIR/ini_${next_year}${next_month}01.nc"
  [[ -f "$next_ini" ]] || {
    echo "Missing endpoint initial condition: $next_ini" >&2
    exit 1
  }
  end_ini="$next_ini"

  clm_path="$CLM_DIR/clm_${year}${month}.nc"
  tmp_start="$CLM_DIR/.clm_${year}${month}.start.nco_tmp.nc"
  tmp_end="$CLM_DIR/.clm_${year}${month}.end.nco_tmp.nc"
  tmp_path="$CLM_DIR/.clm_${year}${month}.nco_tmp.nc"
  rm -f "$tmp_start" "$tmp_end" "$tmp_path"

  start_epoch=$(date -u -d "$start_date 00:00:00" +%s)
  end_epoch=$(date -u -d "$end_date 00:00:00" +%s)
  start_rel=$(((start_epoch - REF_EPOCH) / 86400))
  end_rel=$(((end_epoch - REF_EPOCH) / 86400))
  month_days=$(((end_epoch - start_epoch) / 86400))

  echo "Processing $year-$month ($(date -u +%H:%M:%S))"

  # Promote ocean_time to the record dimension before ncrcat.
  "$NCO_BIN/ncks" -O -6 --mk_rec_dmn ocean_time "$ini_path" "$tmp_start"
  "$NCO_BIN/ncks" -O -6 --mk_rec_dmn ocean_time "$end_ini" "$tmp_end"

  # Stream the two record values into the output; no Python array operations.
  "$NCO_BIN/ncrcat" -O -6 -d ocean_time,0,1 \
    "$tmp_start" "$tmp_end" "$tmp_path"

  ncap_expr="ocean_time(0)=double($start_rel);ocean_time(1)=double($end_rel);abs_time(0)=0;abs_time(1)=$month_days;"
  "$NCO_BIN/ncap2" -O -6 -s "$ncap_expr" "$tmp_path" "$tmp_path"

  ncatted_cmd=("$NCO_BIN/ncatted" -O)
  ncatted_cmd+=("-a" "units,ocean_time,o,c,days since 2000-01-01 00:00:00")
  ncatted_cmd+=("-a" "long_name,ocean_time,o,c,relative time: days since 2000-01-01 00:00:00")
  ncatted_cmd+=("-a" "units,abs_time,o,c,days since ${year}-${month}-01 00:00:00")
  ncatted_cmd+=("-a" "long_name,abs_time,o,c,absolute time")
  ncatted_cmd+=("-a" "calendar,abs_time,o,c,proleptic_gregorian")
  ncatted_cmd+=("-a" "title,global,o,c,ROMS interior climatology")
  ncatted_cmd+=("-a" "ini_time,global,o,c,${year}-${month}-01 00:00:00")
  ncatted_cmd+=("-a" "model_reference_date,global,o,c,2000-01-01 00:00:00")
  ncatted_cmd+=("-a" "adjust_depth_for_sea_surface_height,global,o,c,False")
  ncatted_cmd+=("-a" "source,global,o,c,GLORYS monthly reanalysis")
  ncatted_cmd+=("$tmp_path")
  "${ncatted_cmd[@]}"

  "$NCO_BIN/ncap2" -O -6 -s 'ocean_time@units="days since 2000-01-01 00:00:00";ocean_time@long_name="relative time: days since 2000-01-01 00:00:00";ocean_time@calendar="proleptic_gregorian";abs_time@units="days since '"${year}-${month}-01"' 00:00:00";abs_time@long_name="absolute time";abs_time@calendar="proleptic_gregorian"' "$tmp_path" "$tmp_path"

  mv -f "$tmp_path" "$clm_path"
  rm -f "$tmp_start" "$tmp_end"
  echo "Saved: $clm_path ($(date -u +%H:%M:%S))"
done
