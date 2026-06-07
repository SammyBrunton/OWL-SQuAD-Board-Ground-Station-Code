#!/usr/bin/python3

import pexpect
import serial
import sys
import time
import csv
import threading
import os
import glob
import socket
import subprocess
from datetime import datetime, timezone, timedelta

# ============================================================================
# Absolute Paths Configuration
# ============================================================================
BASE_PATH = "/home/lagrange/SQUAD_Data_Folder"
SCHEDULES_DIR = os.path.join(BASE_PATH, "Schedules")
DATA_DIR = os.path.join(BASE_PATH, "Data")

# ============================================================================
# Gpredict / rotctld Configuration
# ============================================================================
GPREDICT_HOST = "127.0.0.1"
GPREDICT_PORT = 4533
GPREDICT_TIMEOUT_SEC = 1.0

# ============================================================================
# Radio / Mission Configuration
# ============================================================================
TX_HOST = "poincare@poincare.local"
RX_PORT = "/dev/ttyACM0"
RX_BAUD = 115200

FREQ = "916000000"

TX_DEFAULT_SF = "12"
TX_RECFG_SF = "11"

RX_START_SF = "11"
RX_BW = "125"
TX_BW = "125"

CODING_RATE = "5"
CRC_MODE = "on"
HEADER_MODE = "std"
PREAMBLE_TX = "22"
PREAMBLE_RX = "22"

PREPASS_LEAD_SEC = 60
MIDPOINT_OFFSET_SEC = 60  # send B140 one minute before pass midpoint

# ============================================================================
# Global state
# ============================================================================
current_pass_file = None
csv_lock = threading.Lock()

active_profile_lock = threading.Lock()
active_sf = RX_START_SF
active_bw = RX_BW

rx_thread = None
rx_thread_running = False
rx_serial = None
rx_lock = threading.Lock()


def set_active_profile(sf, bw):
    global active_sf, active_bw
    with active_profile_lock:
        active_sf = str(sf)
        active_bw = str(bw)


def get_active_profile():
    with active_profile_lock:
        return active_sf, active_bw


def find_schedule_file():
    search_pattern = os.path.join(SCHEDULES_DIR, "*Schedule*.csv")
    files = glob.glob(search_pattern)
    if not files:
        print(f"[ERROR] No schedule file found in: {SCHEDULES_DIR}")
        sys.exit(1)
    files.sort(reverse=True)
    return files[0]


def get_session_folder(sched_file):
    base_name = os.path.basename(sched_file)
    folder_name = (
        base_name
        .replace(".csv", "")
        .replace("SALE_1_Week_Schedule_for_", "data_")
        .replace("SALE_UTC_Schedule_", "data_")
    )
    session_path = os.path.join(DATA_DIR, folder_name)
    os.makedirs(session_path, exist_ok=True)
    return session_path


schedule_file = find_schedule_file()
SESSION_FOLDER = get_session_folder(schedule_file)


# ============================================================================
# Gpredict metric helpers
# ============================================================================
def query_gpredict_angles():
    """
    Query current azimuth/elevation from a Hamlib rotctld-compatible server.
    Command 'p' typically returns:
        <azimuth>
        <elevation>
    """
    try:
        with socket.create_connection((GPREDICT_HOST, GPREDICT_PORT), timeout=GPREDICT_TIMEOUT_SEC) as sock:
            sock.sendall(b"p\n")
            sock.shutdown(socket.SHUT_WR)

            response = b""
            while True:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                response += chunk

        lines = [line.strip() for line in response.decode("utf-8", errors="ignore").splitlines() if line.strip()]
        if len(lines) >= 2:
            az = float(lines[0])
            el = float(lines[1])
            return round(az, 3), round(el, 3)

    except Exception:
        pass

    return "", ""


def query_gpredict_extended_metrics():
    """
    Placeholder for additional real-time fields requested from Gpredict.
    The current script has a reliable rotctld path for az/el only.
    These are left blank for now so the CSV schema is ready.
    """
    return {
        "altitude_km": "",
        "velocity_kms": "",
        "doppler_100M_hz": "",
        "orbit_phase_deg": "",
        "orbit_number": "",
        "sig_loss_db": "",
        "sig_delay_s": "",
    }


def get_all_tracking_metrics():
    azimuth, elevation = query_gpredict_angles()
    extra = query_gpredict_extended_metrics()
    return {
        "azimuth_deg": azimuth,
        "elevation_deg": elevation,
        **extra,
    }


def log_event(pass_num, status, message, file_path, sf=None, bw=None, metrics=None):
    if not file_path:
        return

    now_utc = datetime.now(timezone.utc)
    timestamp_str = now_utc.strftime("%H:%M:%S")
    date_str = now_utc.strftime("%Y-%m-%d")

    if metrics is None:
        metrics = get_all_tracking_metrics()

    if sf is None or bw is None:
        sf, bw = get_active_profile()

    azimuth = metrics["azimuth_deg"]
    elevation = metrics["elevation_deg"]

    if status == "SENT":
        print(f"[{timestamp_str} UTC] [PASS {pass_num}] TX >>> {message} | SF={sf} BW={bw} | AZ={azimuth} EL={elevation}")
    elif status == "RECEIVED":
        print(f"[{timestamp_str} UTC] [PASS {pass_num}] RX <<< {message} | SF={sf} BW={bw} | AZ={azimuth} EL={elevation}")
    else:
        print(f"[{timestamp_str} UTC] [PASS {pass_num}] {status}: {message} | SF={sf} BW={bw} | AZ={azimuth} EL={elevation}")

    with csv_lock:
        with open(file_path, mode="a", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                date_str,
                timestamp_str,
                pass_num,
                status,
                message,
                sf,
                bw,
                metrics["azimuth_deg"],
                metrics["elevation_deg"],
                metrics["altitude_km"],
                metrics["velocity_kms"],
                metrics["doppler_100M_hz"],
                metrics["orbit_phase_deg"],
                metrics["orbit_number"],
                metrics["sig_loss_db"],
                metrics["sig_delay_s"],
            ])


# ============================================================================
# RX control
# ============================================================================

def rx_reader_loop():
    global rx_thread_running, rx_serial, current_pass_file

    while rx_thread_running:
        try:
            with rx_lock:
                ser = rx_serial

            if ser is None:
                time.sleep(0.05)
                continue

            if ser.in_waiting > 0:
                line = ser.readline().decode("utf-8", errors="ignore").rstrip()
                if line and "PKT" in line and current_pass_file:
                    sf, bw = get_active_profile()
                    metrics = get_all_tracking_metrics()
                    log_event("ACTIVE", "RECEIVED", line, current_pass_file, sf=sf, bw=bw, metrics=metrics)

            time.sleep(0.02)
        except Exception:
            time.sleep(0.1)


def stop_rx_listener():
    global rx_thread_running, rx_serial

    rx_thread_running = False
    time.sleep(0.2)

    with rx_lock:
        ser = rx_serial
        rx_serial = None

    if ser is not None:
        try:
            ser.close()
        except Exception:
            pass


def start_rx_listener_only():
    global rx_thread, rx_thread_running, rx_serial

    stop_rx_listener()

    ser = serial.Serial(RX_PORT, RX_BAUD, timeout=1)
    ser.write(b"\r")
    ser.flush()
    time.sleep(1.0)
    ser.write(b"rx_term\r")
    ser.flush()
    time.sleep(1.0)

    with rx_lock:
        rx_serial = ser

    rx_thread_running = True
    rx_thread = threading.Thread(target=rx_reader_loop, daemon=True)
    rx_thread.start()


def _rx_read_lines(ser, duration=1.0):
    end_t = time.time() + duration
    lines = []
    while time.time() < end_t:
        if ser.in_waiting > 0:
            line = ser.readline().decode("utf-8", errors="ignore").rstrip()
            if line:
                lines.append(line)
        time.sleep(0.02)
    return lines


def _rx_sendline(ser, text, delay=0.4):
    ser.write((text + "\r").encode())
    ser.flush()
    time.sleep(delay)


def _rx_send_escape_only(ser, delay=1.0):
    ser.write(b"\x1b")
    ser.flush()
    time.sleep(delay)


def _rx_wait_for_text(ser, expected_text, timeout=5.0):
    end_t = time.time() + timeout
    while time.time() < end_t:
        if ser.in_waiting > 0:
            line = ser.readline().decode("utf-8", errors="ignore").rstrip()
            if line and expected_text in line:
                return True
        time.sleep(0.02)
    return False


def reconfigure_local_receiver(freq, sf, bw, pass_num=None, pass_file=None):
    try:
        if pass_file:
            log_event(pass_num, "INFO", f"RX reconfig start -> FREQ={freq} SF={sf} BW={bw}", pass_file, sf=sf, bw=bw)

        stop_rx_listener()
        time.sleep(0.5)

        with serial.Serial(RX_PORT, RX_BAUD, timeout=1) as ser:
            ser.write(b"\r")
            ser.flush()
            time.sleep(1.0)
            _rx_read_lines(ser, duration=0.5)

            _rx_sendline(ser, "rx_term", delay=1.0)
            _rx_read_lines(ser, duration=1.0)

            _rx_send_escape_only(ser, delay=1.0)
            ser.write(b"\r")
            ser.flush()
            time.sleep(1.0)
            _rx_read_lines(ser, duration=1.0)

            if pass_file:
                log_event(pass_num, "INFO", "RX reconfig: escaped to quad-shell", pass_file, sf=sf, bw=bw)

            _rx_sendline(ser, "recfg_lora", delay=0.5)

            if not _rx_wait_for_text(ser, "Enter Frequency", timeout=5.0):
                raise RuntimeError("Did not reach recfg_lora frequency prompt")

            _rx_sendline(ser, str(freq), delay=0.5)
            _rx_sendline(ser, str(sf), delay=0.5)
            _rx_sendline(ser, str(bw), delay=0.5)
            _rx_sendline(ser, CODING_RATE, delay=0.5)
            _rx_sendline(ser, CRC_MODE, delay=0.5)
            _rx_sendline(ser, HEADER_MODE, delay=0.5)
            _rx_sendline(ser, PREAMBLE_TX, delay=0.5)
            _rx_sendline(ser, PREAMBLE_RX, delay=1.0)

            _rx_read_lines(ser, duration=1.5)

            if pass_file:
                log_event(pass_num, "INFO", "RX reconfig: recfg_lora sequence sent", pass_file, sf=sf, bw=bw)

            _rx_sendline(ser, "rx_term", delay=1.0)
            _rx_read_lines(ser, duration=1.0)

            if pass_file:
                log_event(pass_num, "INFO", "RX reconfig: rx_term command sent", pass_file, sf=sf, bw=bw)

        time.sleep(0.5)
        start_rx_listener_only()

        if pass_file:
            log_event(pass_num, "INFO", f"RX radio reconfigured to SF {sf}, BW {bw}", pass_file, sf=sf, bw=bw)

        return True

    except Exception as e:
        print(f"\n[RX RECONFIG ERROR] {e}")
        try:
            start_rx_listener_only()
        except Exception:
            pass
        return False


# ============================================================================
# TX helpers
# ============================================================================

def tx_send_squad_b140_via_helper(pass_num, pass_file):
    helper_path = "/home/lagrange/SQUAD_Data_Folder/tx_send_squad_b140_once.py"

    for i in range(3):
        log_event(
            pass_num,
            "INFO",
            f"Calling standalone TX helper for SQuAD B140 ({i + 1}/3).",
            pass_file,
            sf=TX_DEFAULT_SF,
            bw=TX_BW
        )

        result = subprocess.run(
            [sys.executable, helper_path],
            capture_output=True,
            text=True,
            timeout=60
        )

        if result.stdout:
            for line in result.stdout.strip().splitlines():
                log_event(pass_num, "INFO", f"[B140 helper] {line}", pass_file, sf=TX_DEFAULT_SF, bw=TX_BW)

        if result.stderr:
            for line in result.stderr.strip().splitlines():
                if "DeprecationWarning" not in line:
                    log_event(pass_num, "WARNING", f"[B140 helper stderr] {line}", pass_file, sf=TX_DEFAULT_SF, bw=TX_BW)

        if result.returncode != 0:
            raise RuntimeError(f"B140 helper failed with exit code {result.returncode}")


def tx_open_session():
    child = pexpect.spawn(f"ssh -tt {TX_HOST}", encoding="utf-8", timeout=20)
    child.expect(r"poincare@poincare:.*\$")

    child.sendline("~/lora_reboot.py")
    child.expect(r"poincare@poincare:.*\$", timeout=30)

    child.sendline("pkill -f 'cu -l /dev/serial0 -s 115200' >/dev/null 2>&1 || true")
    child.expect(r"poincare@poincare:.*\$", timeout=10)

    child.sendline("fuser -k /dev/serial0 >/dev/null 2>&1 || true")
    child.expect(r"poincare@poincare:.*\$", timeout=10)

    time.sleep(1.5)

    child.sendline("cu -l /dev/serial0 -s 115200")
    child.expect("Connected", timeout=15)

    child.send("\r")
    child.expect("quad-shell", timeout=15)
    return child


def tx_recfg_lora(child, sf):
    child.send("recfg_lora\r")
    time.sleep(0.8)

    child.send(f"{FREQ}\r")
    time.sleep(0.5)
    child.send(f"{sf}\r")
    time.sleep(0.5)
    child.send(f"{TX_BW}\r")
    time.sleep(0.5)
    child.send(f"{CODING_RATE}\r")
    time.sleep(0.5)
    child.send(f"{CRC_MODE}\r")
    time.sleep(0.5)
    child.send(f"{HEADER_MODE}\r")
    time.sleep(0.5)
    child.send(f"{PREAMBLE_TX}\r")
    time.sleep(0.5)
    child.send(f"{PREAMBLE_RX}\r")
    time.sleep(1.0)

    child.expect("quad-shell", timeout=15)


def tx_enter_tx_term(child):
    child.send("tx_term\r")
    child.expect(">", timeout=10)


def tx_send_packet(child, pass_num, pkt, pass_file):
    sf, bw = get_active_profile()
    metrics = get_all_tracking_metrics()
    child.send(pkt + "\r")
    log_event(pass_num, "SENT", pkt, pass_file, sf=sf, bw=bw, metrics=metrics)
    child.expect(">", timeout=20)


def tx_close_session(child):
    try:
        child.send("\x1b")
        time.sleep(0.5)
        child.send("\r~.")
        time.sleep(1.0)
    except Exception:
        pass
    try:
        child.close(force=True)
    except Exception:
        pass
    time.sleep(2.0)


# ============================================================================
# Pass execution
# ============================================================================

def prepare_pass_one_minute_early(pass_num, pass_file):
    set_active_profile(RX_START_SF, RX_BW)

    rx_ok = reconfigure_local_receiver(FREQ, RX_START_SF, RX_BW, pass_num=pass_num, pass_file=pass_file)
    set_active_profile(RX_START_SF, RX_BW)

    if not rx_ok:
        log_event(pass_num, "WARNING", f"RX radio reconfigure to SF {RX_START_SF}, BW {RX_BW} may have failed", pass_file)

    log_event(pass_num, "INFO", "Pre-pass setup complete. Local RX ready on SF11 profile.", pass_file)


def send_packets_until(pass_num, child, stop_time, packets, interval_sec, pass_file):
    while datetime.now(timezone.utc) < stop_time:
        for pkt in packets:
            if datetime.now(timezone.utc) >= stop_time:
                break
            tx_send_packet(child, pass_num, pkt, pass_file)
            time.sleep(interval_sec)


def run_pass(pass_num, row, pass_file):
    child = None
    try:
        start_key = "start_time_utc" if "start_time_utc" in row else "start_time"
        stop_key = "stop_time_utc" if "stop_time_utc" in row else "stop_time"

        start_t = datetime.strptime(row[start_key], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        stop_t = datetime.strptime(row[stop_key], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)

        interval = float(row["interval_ms"]) / 1000.0
        packets = [row.get(f"packet_{i}", "").strip() for i in range(1, 5)]
        packets = [pkt for pkt in packets if pkt]

        if not packets:
            log_event(pass_num, "ERROR", "No packets configured for this pass.", pass_file)
            return

        pass_duration = stop_t - start_t
        trigger_time = start_t + (pass_duration / 2) - timedelta(seconds=MIDPOINT_OFFSET_SEC)
        if trigger_time < start_t:
            trigger_time = start_t

        prep_t = start_t - timedelta(seconds=PREPASS_LEAD_SEC)

        while datetime.now(timezone.utc) < prep_t:
            wait_sec = (prep_t - datetime.now(timezone.utc)).total_seconds()
            print(
                f"Waiting for Pass {pass_num} prep (UTC {prep_t.strftime('%H:%M:%S')}) - {int(wait_sec)}s remaining...",
                end="\r"
            )
            time.sleep(1)

        print("\n" + "=" * 50)
        log_event(pass_num, "INFO", "Preparing local receiver 1 minute before pass.", pass_file)
        prepare_pass_one_minute_early(pass_num, pass_file)

        while datetime.now(timezone.utc) < start_t:
            wait_sec = (start_t - datetime.now(timezone.utc)).total_seconds()
            print(
                f"Pass {pass_num} armed. Waiting for UTC {start_t.strftime('%H:%M:%S')} - {int(wait_sec)}s remaining...",
                end="\r"
            )
            time.sleep(1)

        print("")
        log_event(
            pass_num,
            "INFO",
            f"Pass started. Will send 3 SQuAD reconfigure packets at {trigger_time.strftime('%H:%M:%S')} UTC (1 minute before pass midpoint).",
            pass_file
        )

        while datetime.now(timezone.utc) < trigger_time:
            wait_sec = (trigger_time - datetime.now(timezone.utc)).total_seconds()
            print(
                f"Pass {pass_num} active. Waiting to send SQuAD reconfigure packets at {trigger_time.strftime('%H:%M:%S')} UTC - {int(wait_sec)}s remaining...",
                end="\r"
            )
            time.sleep(1)

        print("")

        # Send B140 helper x3
        tx_send_squad_b140_via_helper(pass_num, pass_file)

        # Then operate on SF11 for the rest of the pass
        if datetime.now(timezone.utc) < stop_t:
            child = tx_open_session()

            tx_recfg_lora(child, TX_RECFG_SF)
            set_active_profile(TX_RECFG_SF, TX_BW)
            log_event(pass_num, "INFO", f"TX radio reconfigured to SF {TX_RECFG_SF}, BW {TX_BW}", pass_file)

            tx_enter_tx_term(child)
            log_event(pass_num, "INFO", "TX terminal ready.", pass_file)
            log_event(pass_num, "INFO", "Operating on SF11/BW125 for remainder of the pass.", pass_file)

            send_packets_until(pass_num, child, stop_t, packets, interval, pass_file)

        # Restore TX default at end; RX remains on SF11 in this mode
        if child is not None:
            try:
                child.send("\x1b")
                time.sleep(0.8)
                child.send("\r")
                child.expect("quad-shell", timeout=10)
                time.sleep(0.8)
            except Exception:
                pass

            try:
                tx_recfg_lora(child, TX_DEFAULT_SF)
                log_event(pass_num, "INFO", f"TX radio reconfigured to SF {TX_DEFAULT_SF}, BW {TX_BW}", pass_file)
            except Exception:
                pass

            tx_close_session(child)

        log_event(pass_num, "INFO", "Pass complete. TX restored to SF12.", pass_file)
        log_event(pass_num, "INFO", "Window closed cleanly.", pass_file)

    except subprocess.TimeoutExpired:
        log_event(pass_num, "ERROR", "B140 helper timed out.", pass_file, sf=TX_DEFAULT_SF, bw=TX_BW)
        try:
            if child is not None:
                tx_close_session(child)
        except Exception:
            pass
    except KeyboardInterrupt:
        log_event(pass_num, "INFO", "Keyboard interrupt received. Closing pass safely.", pass_file)
        raise
    except Exception as e:
        log_event(pass_num, "ERROR", str(e), pass_file)
        try:
            if child is not None:
                tx_close_session(child)
        except Exception:
            pass


# ============================================================================
# Main
# ============================================================================

def main():
    global current_pass_file

    print("=" * 60)
    print("SQuAD Mission Scheduler - STRICT UTC MODE")
    print(f"Data Folder: {SESSION_FOLDER}")
    print("=" * 60 + "\n")

    try:
        with open(schedule_file, mode="r") as f:
            schedule = list(csv.DictReader(f))

        for i, row in enumerate(schedule, 1):
            start_key = "start_time_utc" if "start_time_utc" in row else "start_time"
            start_time = datetime.strptime(row[start_key], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            pass_timestamp = start_time.strftime("%Y%m%d_%H%M%S")

            current_pass_file = os.path.join(SESSION_FOLDER, f"Pass_{i}_{pass_timestamp}_UTC.csv")

            with open(current_pass_file, "w", newline="") as f:
                csv.writer(f).writerow([
                    "Date_UTC",
                    "Time_UTC",
                    "Source_Pass",
                    "Type",
                    "Message",
                    "SF",
                    "BW_kHz",
                    "Azimuth_deg",
                    "Elevation_deg",
                    "Altitude_km",
                    "Velocity_km_s",
                    "Doppler_at_100M_Hz",
                    "Orbit_Phase_deg",
                    "Orbit_Number",
                    "Sig_Loss_dB",
                    "Sig_Delay_s",
                ])

            run_pass(i, row, current_pass_file)
            print("=" * 50 + "\n")

            current_pass_file = None

    except KeyboardInterrupt:
        print("\n[HALT] Closing script.")
    finally:
        stop_rx_listener()


if __name__ == "__main__":
    main()