import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pprint import pformat
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))


def run_local_loop():
    interval_seconds = 5 * 60
    next_run = time.monotonic()
    print("Local polling enabled: checking now and every 5 minutes. Press Ctrl+C to stop.")

    try:
        while True:
            delay = next_run - time.monotonic()
            if delay > 0:
                time.sleep(delay)

            print(f"\nStarting local inverter check at {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}.")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).resolve())],
                check=False,
            )
            if result.returncode:
                print(f"Inverter check failed with exit code {result.returncode}; will retry next interval.")

            next_run += interval_seconds
            if next_run <= time.monotonic():
                next_run = time.monotonic() + interval_seconds
    except KeyboardInterrupt:
        print("\nLocal polling stopped.")


if __name__ == "__main__" and "--loop" in sys.argv:
    run_local_loop()
    raise SystemExit(0)


def required_config(name):
    value = os.getenv(name)
    if not value:
        raise ValueError(f"Missing required configuration: {name}")
    return value


def parse_json_response(response, endpoint):
    response.raise_for_status()
    try:
        return response.json()
    except requests.exceptions.JSONDecodeError as exc:
        content_type = response.headers.get("Content-Type", "unknown")
        raise RuntimeError(
            f"{endpoint} returned a non-JSON response "
            f"(HTTP {response.status_code}, Content-Type: {content_type}). "
            "Check DEYE_BASE_URL, regional server selection, and whether a "
            "proxy or network page intercepted the request."
        ) from exc


# --- CONFIGURATION ---
DEYE_BASE_URL = (os.getenv("DEYE_BASE_URL") or "https://deyecloud.com").rstrip("/")
APP_ID = required_config("DEYE_APP_ID")
APP_SECRET = required_config("DEYE_APP_SECRET")
DEYE_EMAIL = required_config("DEYE_EMAIL")
DEYE_PASSWORD = required_config("DEYE_PASSWORD")
INVERTER_SN = required_config("INVERTER_SN")

TG_BOT_TOKEN = required_config("TG_BOT_TOKEN")
TG_CHAT_ID = required_config("TG_CHAT_ID")

# --- THRESHOLDS ---
MAX_LOAD_WATTS = 3500     # Alert when consumption exceeds 3,500W
LOW_BATTERY_PCT = 25      # Alert when battery drops to or below 25%
HIGH_BATTERY_PCT = 95     # Alert when battery reaches or exceeds 95%
ALERT_ON_GRID_IMPORT = True
ALERT_ON_SOLAR_BATTERY_CHARGING = True
SEND_BASE_MESSAGE_EVERY_RUN = True
GRID_IMPORT_THRESHOLD_W = 50
GRID_NEAR_ZERO_THRESHOLD_W = 50
REPORT_TIMEZONE = timezone(timedelta(hours=8), "Asia/Manila")
ALERT_STATE_FILE = Path(
    os.getenv(
        "SOLAR_ALERT_STATE_FILE",
        str(Path(__file__).with_name(".solar_alert_state.json")),
    )
)


def load_alert_state():
    if not ALERT_STATE_FILE.exists():
        return {}

    state = json.loads(ALERT_STATE_FILE.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or any(
        key in state and not isinstance(state[key], bool)
        for key in ("grid_importing", "solar_charging", "battery_discharging")
    ):
        raise ValueError(f"Invalid alert state file: {ALERT_STATE_FILE}")
    if state.get("daily_summary_date") is not None and not isinstance(
        state["daily_summary_date"], str
    ):
        raise ValueError(f"Invalid alert state file: {ALERT_STATE_FILE}")
    return state


def save_alert_state(state):
    temporary_file = ALERT_STATE_FILE.with_suffix(".tmp")
    temporary_file.write_text(json.dumps(state), encoding="utf-8")
    temporary_file.replace(ALERT_STATE_FILE)


def format_watts(metrics, key):
    value = metrics.get(key)
    return f"{value:,.1f} W" if value is not None else "unavailable"


def format_energy(metrics, key):
    value = metrics.get(key)
    return f"{value:,.1f} kWh" if value is not None else "unavailable"


def send_telegram(message):
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": TG_CHAT_ID, "text": message},
        timeout=15,
    )
    try:
        result = response.json()
    except requests.exceptions.JSONDecodeError as exc:
        raise RuntimeError(
            f"Telegram returned a non-JSON response (HTTP {response.status_code}). "
            "Check that TG_BOT_TOKEN is the raw token from BotFather."
        ) from exc

    if not response.ok or not result.get("ok"):
        description = result.get("description", "No error description provided")
        raise RuntimeError(
            f"Telegram API error (HTTP {response.status_code}): {description}. "
            "Check that TG_BOT_TOKEN is the raw token from BotFather, without "
            "a 'bot' prefix, and that TG_CHAT_ID is correct."
        )

# 1. Authenticate with Deye Cloud
hashed_pw = hashlib.sha256(DEYE_PASSWORD.encode('utf-8')).hexdigest()
token_resp = requests.post(
    f"{DEYE_BASE_URL}/v1.0/account/token?appId={APP_ID}",
    json={"appSecret": APP_SECRET, "email": DEYE_EMAIL, "password": hashed_pw}
)
token_resp = parse_json_response(token_resp, "Deye token endpoint")

access_token = token_resp.get("accessToken")
if not access_token:
    raise RuntimeError("Deye Cloud did not return an access token")
headers = {"Authorization": f"bearer {access_token}"}

# 2. Fetch Latest Inverter Data
data_resp = requests.post(
    f"{DEYE_BASE_URL}/v1.0/device/latest",
    headers=headers,
    json={"deviceList": [INVERTER_SN]}
)
data_resp = parse_json_response(data_resp, "Deye device endpoint")

# Parse metrics into a clean dictionary
data_list = data_resp["deviceDataList"][0]["dataList"]
metrics = {}
for item in data_list:
    try:
        metrics[item["key"]] = float(item["value"])
    except (TypeError, ValueError):
        continue

print("Current inverter metrics:")
print(pformat(metrics, sort_dicts=True))

# 3. Check Thresholds (Verify keys match your inverter's output)
load_watts = metrics.get("TotalLoadPower", metrics.get("TotalConsumptionPower", 0))
battery_soc = metrics.get("SOC", metrics.get("BMSSOC"))
if battery_soc is None:
    raise ValueError("Missing inverter battery metric: SOC or BMSSOC")

required_metrics = {
    "TotalGridPower",
    "TotalDCInputPower",
    "TotalConsumptionPower",
    "BMSCurrent",
    "BMSVoltage",
}
missing_metrics = required_metrics.difference(metrics)
if missing_metrics:
    raise ValueError(
        "Missing inverter metrics required for grid/solar alerts: "
        + ", ".join(sorted(missing_metrics))
    )

grid_importing = metrics["TotalGridPower"] > GRID_IMPORT_THRESHOLD_W
solar_charging = (
    metrics["TotalDCInputPower"] > metrics["TotalConsumptionPower"]
    and metrics["BMSCurrent"] < 0
    and abs(metrics["TotalGridPower"]) <= GRID_NEAR_ZERO_THRESHOLD_W
)
battery_discharging = metrics["BMSCurrent"] > 0
previous_state = load_alert_state()
now = datetime.now(REPORT_TIMEZONE)
today = now.date().isoformat()
daily_summary_due = (
    now.hour == 23
    and abs(now.minute - 30) <= 5
    and previous_state.get("daily_summary_date") != today
)

alerts = []
if load_watts > MAX_LOAD_WATTS:
    alerts.append(f"⚡ High Consumption Alert: Current load is {load_watts}W (Limit: {MAX_LOAD_WATTS}W)")

if battery_soc <= LOW_BATTERY_PCT:
    alerts.append(f"🪫 Low Battery Alert: Battery is at {battery_soc}%")
elif battery_soc >= HIGH_BATTERY_PCT:
    alerts.append(f"🔋 Battery Charged: Battery reached {battery_soc}%")

if (
    ALERT_ON_GRID_IMPORT
    and grid_importing
    and not previous_state.get("grid_importing", False)
):
    alerts.append("🔌 Grid power started.")

if (
    ALERT_ON_SOLAR_BATTERY_CHARGING
    and solar_charging
    and not previous_state.get("solar_charging", False)
):
    alerts.append("☀️ Solar started charging the battery.")

if battery_discharging and not previous_state.get("battery_discharging", False):
    alerts.append(
        "🔋 Battery is powering your home "
        f"({metrics['BMSVoltage'] * metrics['BMSCurrent']:,.0f} W)."
    )

current_state = {
    "grid_importing": grid_importing,
    "solar_charging": solar_charging,
    "battery_discharging": battery_discharging,
    "daily_summary_date": (
        today
        if daily_summary_due
        else previous_state.get("daily_summary_date")
    ),
}

# 4. Build and print a time-stamped status before attempting Telegram delivery
if SEND_BASE_MESSAGE_EVERY_RUN or alerts or daily_summary_due:
    home_usage_watts = max(metrics["TotalConsumptionPower"], 0)
    solar_to_home_watts = min(
        max(metrics["TotalDCInputPower"], 0),
        home_usage_watts,
    )
    solar_and_battery_powering_home = (
        not grid_importing
        and battery_discharging
        and solar_to_home_watts > 0
        and solar_to_home_watts < home_usage_watts
    )
    battery_to_home_watts = home_usage_watts - solar_to_home_watts

    if grid_importing:
        power_status = (
            f"Power Source: Grid | Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')}"
        )
    elif solar_and_battery_powering_home:
        power_status = (
            "Power Source: Solar + Battery | Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')}"
        )
    elif battery_discharging:
        power_status = (
            "Power Source: Battery | Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')}"
        )
    elif solar_charging:
        battery_charge_power = abs(metrics["BMSVoltage"] * metrics["BMSCurrent"])
        power_status = (
            "Power Source: Solar |  Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')} | "
            f"Battery charging: {battery_charge_power:,.0f} W"
        )
    elif metrics["TotalDCInputPower"] > 0:
        power_status = (
            f"Power Source: Solar |  Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')}"
        )
    else:
        power_status = (
            f"Power Source: Grid + Solar |  Current Usage: "
            f"{format_watts(metrics, 'TotalConsumptionPower')}"
        )

    message_lines = [f"{now.strftime('%Y-%m-%d %H:%M')} Asia/Manila"]
    if alerts:
        message_lines.extend(["", *alerts, ""])

    message_lines.extend([
        f"Battery: {battery_soc:,.1f}%",
        power_status,
        f"Total energy purchased today: {format_energy(metrics, 'DailyEnergyPurchased')}.",
    ])

    if solar_and_battery_powering_home:
        message_lines.extend(
            [
                f"From solar: {solar_to_home_watts:,.0f} W.",
                f"From battery: {battery_to_home_watts:,.0f} W.",
            ]
        )
    elif not grid_importing and metrics["TotalDCInputPower"] > 0:
        message_lines.insert(
            3,
            f"Solar Energy Production: {format_watts(metrics, 'TotalDCInputPower')}.",
        )

    if daily_summary_due:
        message_lines.extend(
            [
                "",
                "Daily Metrics:",
                f"Total energy used today: {format_energy(metrics, 'DailyConsumption')}",
                f"Solar energy generated today: {format_energy(metrics, 'DailyActiveProduction')}",
                f"{format_energy(metrics, 'DailyChargingEnergy')} was charged to the battery today",
                f"but {format_energy(metrics, 'DailyDischargingEnergy')} was used from the battery as well.",
                f"leaving {battery_soc:,.1f}% of the battery's capacity.",
                f"Lifetime solar production: {format_energy(metrics, 'PVCumulativePowerGenerationActive')}",
            ]
        )

    message = "\n".join(message_lines)
    print("\nTelegram message:")
    print(message)
    print("\nSending alerts to Telegram...")
    send_telegram(message)
    print("Telegram notification sent.")
    save_alert_state(current_state)
else:
    print("\nNo alerts triggered; Telegram notification not sent.")
    save_alert_state(current_state)
