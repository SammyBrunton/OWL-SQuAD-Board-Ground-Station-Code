#!/usr/bin/python3
# Sammy Brunton - SQuAD Mission Control Script
# Automated Weekly SQuAD Scheduler That Controls Everything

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

# Script filenames located in BASE_PATH
GEN_SCRIPT = os.path.join(BASE_PATH, "schedule_passes.py")
EXEC_SCRIPT = os.path.join(BASE_PATH, "execute_schedule.py")

def run_mission():
    # 1. Calculate Date Range using UTC
    # Use timezone.utc to ensure the folder name matches the UTC schedule
    now_utc = datetime.now(timezone.utc)
    start_date = now_utc.strftime('%Y-%m-%d')
    end_date = (now_utc + timedelta(days=7)).strftime('%Y-%m-%d')
    date_range = f"{start_date}_to_{end_date}"

    print("="*60)
    print(f"STARTING WEEKLY MISSION (UTC): {date_range}")
    print("="*60)

    # 2. Ensure parent directories exist
    for folder in [SCHEDULES_DIR, DATA_DIR]:
        if not os.path.exists(folder):
            os.makedirs(folder)
            print(f"[INFO] Created parent directory: {folder}")

    # 3. Run the Schedule Generator
    print(f"\n[STEP 1] Generating UTC schedule for {date_range}...")
    try:
        # Run generator - it will now use UTC to find passes
        subprocess.run([sys.executable, GEN_SCRIPT], check=True, cwd=BASE_PATH)
    except subprocess.CalledProcessError as e:
        print(f"[CRITICAL ERROR] Schedule generation failed: {e}")
        return
    except FileNotFoundError:
        print(f"[CRITICAL ERROR] Could not find {GEN_SCRIPT}")
        return

    # 4. Run the Mission Executor
    print(f"\n[STEP 2] Starting Mission Executor (UTC Monitoring)...")
    print("This will run for 1 week. All logs will be timestamped in UTC.")
    try:
        subprocess.run([sys.executable, EXEC_SCRIPT], check=True, cwd=BASE_PATH)
    except subprocess.CalledProcessError as e:
        print(f"[CRITICAL ERROR] Mission execution failed: {e}")
    except KeyboardInterrupt:
        print("\n[HALT] Mission Control stopped by user.")

if __name__ == "__main__":
    run_mission()