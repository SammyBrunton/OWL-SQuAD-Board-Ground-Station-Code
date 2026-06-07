#!/usr/bin/python3
# TLE -> Satellite Pass Window Generator (Direct File Access: 68458.sat)

import os
import csv
from datetime import datetime, timedelta, timezone
from skyfield.api import load, wgs84, EarthSatellite

# ============================================================================
# Configuration
# ============================================================================
GROUND_LAT = 35.300412
GROUND_LON = -120.661841
GROUND_ELEV = 100
MIN_ELEVATION = 10

# Target Satellite Identity
MY_SAT_CATNUM = "68458"  # Script will look for 68458.sat
MY_SAT_NAME = "SAL-E-SatNOGS"

GPREDICT_DATA_PATH = os.path.expanduser("~/.config/Gpredict/satdata")
DAYS_AHEAD = 7
SCHEDULE_DIR = "/home/lagrange/SQUAD_Data_Folder/Schedules"
INTERVAL_MS = 10000
PACKETS = ["SQuAD packet 1", "CalPoly packet 2", "OWL packet 3", "squad packet 4"]

# ============================================================================
# TLE Fetching
# ============================================================================
def fetch_tle_from_gpredict(catnum, name_fallback):
    path = GPREDICT_DATA_PATH if os.path.exists(GPREDICT_DATA_PATH) else os.path.expanduser("~/.config/gpredict/satdata")
    sat_file = os.path.join(path, f"{catnum}.sat")

    if not os.path.exists(sat_file):
        raise FileNotFoundError(
            f"Satellite file not found: {sat_file}\n"
            f"Make sure you added satellite {catnum} to Gpredict first."
        )

    with open(sat_file, "r") as f:
        tle_data = {}
        for line in f:
            line = line.strip()
            if "=" in line:
                k, v = line.split("=", 1)
                tle_data[k] = v

    if "TLE1" not in tle_data or "TLE2" not in tle_data:
        raise ValueError(f"Missing TLE1/TLE2 in {sat_file}")

    sat_name = tle_data.get("NAME", name_fallback)

    ts = load.timescale()
    satellite = EarthSatellite(tle_data["TLE1"], tle_data["TLE2"], sat_name, ts)

    print(f"Loaded {sat_name} from {catnum}.sat")
    return sat_name, satellite

# ============================================================================
# Pass Prediction
# ============================================================================
def compute_passes(satellite, days_ahead=7):
    ts = load.timescale()
    location = wgs84.latlon(GROUND_LAT, GROUND_LON, elevation_m=GROUND_ELEV)

    now_utc = datetime.now(timezone.utc)
    t0 = ts.from_datetime(now_utc)
    t1 = ts.from_datetime(now_utc + timedelta(days=days_ahead))

    t_events, events = satellite.find_events(location, t0, t1, altitude_degrees=MIN_ELEVATION)

    passes = []
    temp_pass = {"rise": None, "max_elev": 0.0}

    for ti, event in zip(t_events, events):
        if event == 0:  # Rise
            temp_pass["rise"] = ti.utc_datetime()
        elif event == 1:  # Culmination
            alt, _, _ = (satellite - location).at(ti).altaz()
            temp_pass["max_elev"] = alt.degrees
        elif event == 2:  # Set
            if temp_pass["rise"] is not None:
                passes.append((temp_pass["rise"], ti.utc_datetime(), temp_pass["max_elev"]))
                temp_pass = {"rise": None, "max_elev": 0.0}

    return passes

# ============================================================================
# Schedule Generation
# ============================================================================
def generate_schedule(passes, packets, interval_ms):
    os.makedirs(SCHEDULE_DIR, exist_ok=True)

    now_utc = datetime.now(timezone.utc)
    start_str = now_utc.strftime("%Y-%m-%d")
    end_str = (now_utc + timedelta(days=DAYS_AHEAD)).strftime("%Y-%m-%d")
    filename = f"SALE_UTC_Schedule_{start_str}_to_{end_str}.csv"
    output_path = os.path.join(SCHEDULE_DIR, filename)

    with open(output_path, mode="w", newline="") as f:
        fieldnames = [
            "start_time_utc",
            "stop_time_utc",
            "max_elevation_deg",
            "interval_ms",
            "packet_1",
            "packet_2",
            "packet_3",
            "packet_4",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for i, (rise_dt, set_dt, max_elev) in enumerate(passes, 1):
            row = {
                "start_time_utc": rise_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "stop_time_utc": set_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "max_elevation_deg": f"{max_elev:.2f}",
                "interval_ms": interval_ms,
                "packet_1": packets[0] if len(packets) > 0 else "",
                "packet_2": packets[1] if len(packets) > 1 else "",
                "packet_3": packets[2] if len(packets) > 2 else "",
                "packet_4": packets[3] if len(packets) > 3 else "",
            }
            writer.writerow(row)
            print(f"  Pass {i} (UTC): {row['start_time_utc']} -> {row['stop_time_utc']} ({max_elev:.1f} deg)")

    return output_path

# ============================================================================
# Main Execution
# ============================================================================
def main():
    print("--- SQuAD UTC Schedule Generator ---")
    try:
        _, satellite = fetch_tle_from_gpredict(MY_SAT_CATNUM, MY_SAT_NAME)
        passes = compute_passes(satellite, days_ahead=DAYS_AHEAD)

        if not passes:
            print("No passes found.")
            return

        path = generate_schedule(passes, PACKETS, INTERVAL_MS)
        print(f"\nUTC Schedule saved: {path}")

    except Exception as e:
        print(f"[ERROR] {e}")

if __name__ == "__main__":
    main()