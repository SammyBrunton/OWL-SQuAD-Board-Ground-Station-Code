#!/usr/bin/python3
# Mission Control - Automated Weekly SQuAD Scheduler

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

# ============================================================================
# Paths Configuration
# ============================================================================
BASE_PATH = "/home/lagrange/SQUAD_Data_Folder"
SCHEDULES_DIR = os.path.join(BASE_PATH, "Schedules")
DATA_DIR = os.path.join(BASE_PATH, "Data")

GEN_SCRIPT = os.path.join(BASE_PATH, "new_schedule_passes_for_dif_radio_configs.py")
EXEC_SCRIPT = os.path.join(BASE_PATH, "new_execute_schedule_for_new_radio_configs.py")


def run_mission():
    now_utc = datetime.now(timezone.utc)
    start_date = now_utc.strftime('%Y-%m-%d')
    end_date = (now_utc + timedelta(days=7)).strftime('%Y-%m-%d')
    date_range = f"{start_date}_to_{end_date}"

    print("=" * 60)
    print(f"STARTING WEEKLY MISSION (UTC): {date_range}")
    print("=" * 60)

    for folder in [SCHEDULES_DIR, DATA_DIR]:
        if not os.path.exists(folder):
            os.makedirs(folder)
            print(f"[INFO] Created parent directory: {folder}")

    print(f"\n[STEP 1] Generating UTC schedule for {date_range}...")
    try:
        subprocess.run([sys.executable, GEN_SCRIPT], check=True, cwd=BASE_PATH)
    except subprocess.CalledProcessError as e:
        print(f"[CRITICAL ERROR] Schedule generation failed: {e}")
        return
    except FileNotFoundError:
        print(f"[CRITICAL ERROR] Could not find {GEN_SCRIPT}")
        return

    print("\n[STEP 2] Starting Mission Executor (UTC Monitoring)...")
    print("This will run for 1 week. All logs will be timestamped in UTC.")
    try:
        subprocess.run([sys.executable, EXEC_SCRIPT], check=True, cwd=BASE_PATH)
    except subprocess.CalledProcessError as e:
        print(f"[CRITICAL ERROR] Mission execution failed: {e}")
    except KeyboardInterrupt:
        print("\n[HALT] Mission Control stopped by user.")


if __name__ == "__main__":
    run_mission()