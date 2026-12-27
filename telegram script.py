import hashlib
import requests

# --- CONFIGURATION ---
DEYE_BASE_URL = "https://deyecloud.com" # Change to us1 if in Americas
APP_ID = "YOUR_DEYE_APP_ID"
APP_SECRET = "YOUR_DEYE_APP_SECRET"
DEYE_EMAIL = "YOUR_DEYE_EMAIL"
DEYE_PASSWORD = "YOUR_DEYE_PASSWORD"
INVERTER_SN = "YOUR_INVERTER_SERIAL_NUMBER"

TG_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"
TG_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID"

# --- THRESHOLDS ---
MAX_LOAD_WATTS = 3500     # Alert when consumption exceeds 3,500W
LOW_BATTERY_PCT = 25      # Alert when battery drops to or below 25%
HIGH_BATTERY_PCT = 95     # Alert when battery reaches or exceeds 95%

def send_telegram(message):
    url = f"https://telegram.org{TG_BOT_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": TG_CHAT_ID, "text": message})

# 1. Authenticate with Deye Cloud
hashed_pw = hashlib.sha256(DEYE_PASSWORD.encode('utf-8')).hexdigest()
token_resp = requests.post(
    f"{DEYE_BASE_URL}/v1.0/account/token?appId={APP_ID}",
    json={"appSecret": APP_SECRET, "email": DEYE_EMAIL, "password": hashed_pw}
).json()

access_token = token_resp.get("accessToken")
headers = {"Authorization": f"bearer {access_token}"}

# 2. Fetch Latest Inverter Data
data_resp = requests.post(
    f"{DEYE_BASE_URL}/v1.0/device/latest",
    headers=headers,
    json={"deviceList": [INVERTER_SN]}
).json()

# Parse metrics into a clean dictionary
data_list = data_resp["deviceDataList"][0]["dataList"]
metrics = {item["key"]: float(item["value"]) for item in data_list if item["value"].replace('.','',1).isdigit()}

# Uncomment the line below on your first run to see your inverter's exact metric names:
# print(metrics)

# 3. Check Thresholds (Verify keys match your inverter's output)
load_watts = metrics.get("TotalLoadPower", 0)  # Sometimes named 'LoadPower'
battery_soc = metrics.get("SOC", 100)          # Sometimes named 'BatterySOC'

alerts = []
if load_watts > MAX_LOAD_WATTS:
    alerts.append(f"⚡ High Consumption Alert: Current load is {load_watts}W (Limit: {MAX_LOAD_WATTS}W)")

if battery_soc <= LOW_BATTERY_PCT:
    alerts.append(f"🪫 Low Battery Alert: Battery is at {battery_soc}%")
elif battery_soc >= HIGH_BATTERY_PCT:
    alerts.append(f"🔋 Battery Charged: Battery reached {battery_soc}%")

# 4. Send Telegram Notification
if alerts:
    send_telegram("\n".join(alerts))
