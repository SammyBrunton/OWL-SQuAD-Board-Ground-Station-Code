#!/usr/bin/python3
# Sammy Brunton - SQuAD Execute Schedule Script
# Transmits packets during the schedule made by schedule_passes.py
# Then logs all packets sent and received during each pass in the schedule

import pexpect
import serial
import sys
import time
import csv
import threading
import os
import glob
from datetime import datetime, timezone

# ============================================================================
# Absolute Paths Configuration
# ============================================================================
BASE_PATH = "/home/lagrange/SQUAD_Data_Folder"
SCHEDULES_DIR = os.path.join(BASE_PATH, "Schedules")
DATA_DIR = os.path.join(BASE_PATH, "Data")

# Global variables for thread-safe unified logging
current_pass_file = None
csv_lock = threading.Lock()

def find_schedule_file():
    """Finds the most recent schedule file in the absolute Schedules folder."""
    # Look for the new UTC naming convention or the old format
    search_pattern = os.path.join(SCHEDULES_DIR, "*Schedule*.csv")
    files = glob.glob(search_pattern)
    if not files:
        print(f"[ERROR] No schedule file found in: {SCHEDULES_DIR}")
        sys.exit(1)
    files.sort(reverse=True)
    return files[0]

def get_session_folder(sched_file):
    """Creates a subfolder inside /home/lagrange/SQUAD_Data_Folder/Data."""
    base_name = os.path.basename(sched_file)
    folder_name = base_name.replace(".csv", "").replace("SALE_1_Week_Schedule_for_", "data_")
    session_path = os.path.join(DATA_DIR, folder_name)
    if not os.path.exists(session_path):
        os.makedirs(session_path)
    return session_path

# Configuration
lora_tx_addr = "poincare@poincare.local"
rx_port = "/dev/ttyACM0"
schedule_file = find_schedule_file()
SESSION_FOLDER = get_session_folder(schedule_file)

def log_event(pass_num, status, message, file_path):
    """Unified logger: Converts local PC time to UTC and logs it."""
    if not file_path:
        return 
        
    # GET LOCAL TIME AND CONVERT TO UTC
    now_utc = datetime.now(timezone.utc)
    timestamp_str = now_utc.strftime("%H:%M:%S")
    date_str = now_utc.strftime("%Y-%m-%d")
    
    # Terminal Output (labeled UTC)
    if status == "SENT":
        print(f"[{timestamp_str} UTC] [PASS {pass_num}] TX >>> {message}")
    elif status == "RECEIVED":
        print(f"[{timestamp_str} UTC] [PASS {pass_num}] RX <<< {message}")
    else:
        print(f"[{timestamp_str} UTC] [INFO] {message}")

    # File Output
    with csv_lock:
        with open(file_path, mode='a', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([date_str, timestamp_str, pass_num, status, message])

def rx_listener():
    """Background thread: Monitors receiver and logs to the ACTIVE pass file."""
    global current_pass_file
    try:
        with serial.Serial(rx_port, 115200, timeout=1) as ser:
            ser.write(b'\r\n')
            time.sleep(1)
            ser.write(b'rx_term\r\n')
            while True:
                if ser.in_waiting > 0:
                    line = ser.readline().decode('utf-8', errors='ignore').strip()
                    if line and "PKT" in line:
                        log_event("ACTIVE", "RECEIVED", line, current_pass_file)
    except Exception as e:
        print(f"\n[RX ERROR] {e}")

def run_pass(pass_num, row, pass_file):
    """Executes a single transmission window using UTC comparisons."""
    child = None
    try:
        # Determine which column name is used (supports start_time or start_time_utc)
        stop_key = 'stop_time_utc' if 'stop_time_utc' in row else 'stop_time'
        
        # Parse stop time and explicitly treat it as UTC
        stop_t = datetime.strptime(row[stop_key], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        interval = float(row['interval_ms']) / 1000.0
        packets = [row[f'packet_{i}'] for i in range(1, 5)]

        log_event(pass_num, "INFO", "Opening TX Session...", pass_file)
        
        child = pexpect.spawn(f"ssh -tt {lora_tx_addr}", encoding='utf-8', timeout=20)
        child.expect(r'poincare@poincare:.*\$')
        child.sendline("~/lora_reboot.py")
        child.expect(r'poincare@poincare:.*\$', timeout=30)
        child.sendline("cu -l /dev/serial0 -s 115200")
        child.expect(r'Connected')
        child.send("\r")
        child.expect(r'quad-shell')
        child.send("tx_term\r")
        child.expect(r'>', timeout=10)

        log_event(pass_num, "INFO", "TX Session Ready.", pass_file)

        # Compare UTC now to UTC stop time
        while datetime.now(timezone.utc) < stop_t:
            for pkt in packets:
                if datetime.now(timezone.utc) >= stop_t: break
                child.send(f"{pkt}\r")
                log_event(pass_num, "SENT", pkt, pass_file)
                child.expect(r'>', timeout=10)
                time.sleep(interval)

        child.send('\x1b\r~.') 
        child.close()
        log_event(pass_num, "INFO", "Window closed cleanly.", pass_file)

    except Exception as e:
        log_event(pass_num, "ERROR", str(e), pass_file)

def main():
    global current_pass_file
    print("="*60)
    print(f"SQuAD Mission Scheduler - STRICT UTC MODE")
    print(f"Data Folder: {SESSION_FOLDER}")
    print("="*60 + "\n")

    threading.Thread(target=rx_listener, daemon=True).start()

    try:
        with open(schedule_file, mode='r') as f:
            schedule = list(csv.DictReader(f))

        for i, row in enumerate(schedule, 1):
            # Check for UTC specific headers from the generator script
            start_key = 'start_time_utc' if 'start_time_utc' in row else 'start_time'
            
            # Parse CSV time as UTC
            start_time = datetime.strptime(row[start_key], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
            pass_timestamp = start_time.strftime("%Y%m%d_%H%M%S")
            
            current_pass_file = os.path.join(SESSION_FOLDER, f"Pass_{i}_{pass_timestamp}_UTC.csv")

            # Initialize file
            with open(current_pass_file, 'w', newline='') as f:
                csv.writer(f).writerow(["Date_UTC", "Time_UTC", "Source_Pass", "Type", "Message"])

            while datetime.now(timezone.utc) < start_time:
                wait_sec = (start_time - datetime.now(timezone.utc)).total_seconds()
                print(f"Waiting for Pass {i} (UTC {start_time.strftime('%H:%M:%S')}) - {int(wait_sec)}s remaining...", end='\r')
                time.sleep(1)

            print("\n" + "="*50)
            run_pass(i, row, current_pass_file)
            print("="*50 + "\n")
            
            current_pass_file = None

    except KeyboardInterrupt:
        print("\n[HALT] Closing script.")
        sys.exit(0)

if __name__ == "__main__":
    main()