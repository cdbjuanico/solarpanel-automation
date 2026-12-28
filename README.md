# Solar Automation

Checks inverter readings from Deye Cloud and sends solar, grid, battery, and
energy status messages to a Telegram chat.

## Features

- Reads live inverter metrics from Deye Cloud.
- Reports current time (Asia/Manila), battery level, power source, current
  household usage, and daily grid energy purchased.
- Calculates battery power from `BMSVoltage × BMSCurrent`.
- Sends the base status message every run, even when no alert threshold or
  power-source transition is triggered.
- When solar and battery are both supplying the home, reports home usage and
  an estimated split between solar and battery. Solar is allocated up to its
  live generation, with the remaining load assigned to the battery.
- Sends alerts when:
  - Household load exceeds 3,500 W.
  - Battery state of charge reaches 25% or lower, or 95% or higher.
  - Grid import starts.
  - Solar starts charging the battery.
  - Battery starts powering the home.
- Sends a daily energy summary once during the 11:25–11:35 pm Asia/Manila
  window. The summary includes daily consumption, solar production, battery
  charge/discharge energy, and lifetime solar production.
- Prints inverter metrics and any outgoing Telegram message in the run log.

Alerts appear immediately after the timestamp in each message. Grid, solar,
and battery transition alerts are stateful, so they are sent when a condition
starts rather than on every run while it continues. The state file is
`.solar_alert_state.json` and is ignored by Git.

## Configure and run locally

Requires Python 3.12 or newer.

1. Copy `.env.example` to `.env`.
2. Fill in the Deye and Telegram values in `.env`. Use the Deye regional API
   base URL for `DEYE_BASE_URL` (for example,
   `https://eu1-developer.deyecloud.com` if that is your configured endpoint).
3. Install dependencies and run the script from the project directory:

   ```powershell
   py -m pip install -r requirements.txt
   py "telegram script.py"
   ```

To keep polling locally, run:

   ```powershell
   py "telegram script.py" --loop
   ```

Loop mode checks immediately and then every five minutes. Keep the terminal
open while it runs; press **Ctrl+C** to stop. If GitHub Actions is also
enabled, both may send alerts, so disable one scheduler to avoid duplicate
checks and messages.

Never commit `.env` or share its contents. It is excluded by `.gitignore`.

## Run automatically with GitHub Actions

The workflow at `.github/workflows/solar-alerts.yml` runs every five minutes
(`2, 7, 12, ... 57` minutes past each hour, UTC) and also supports manual runs.
GitHub may delay scheduled runs, so they are not guaranteed to start exactly on
the cron minute. Scheduled workflows run from the repository's default branch;
push the workflow and script there to enable the schedule.

In the repository, open **Settings → Secrets and variables → Actions** and add
these **repository secrets**:

- `DEYE_APP_ID`
- `DEYE_APP_SECRET`
- `DEYE_EMAIL`
- `DEYE_PASSWORD`
- `INVERTER_SN`
- `TG_BOT_TOKEN`
- `TG_CHAT_ID`

Add `DEYE_BASE_URL` as a repository **variable** if you need to override the
default Deye endpoint. For example, use the regional endpoint configured for
your Deye account.

The workflow uses a GitHub-hosted `ubuntu-latest` runner and caches the alert
state between runs. To test it, go to **Actions → Solar alerts → Run workflow**.

## Metrics and assumptions

- `SOC`, falling back to `BMSSOC`, is the displayed battery percentage.
- Positive `TotalGridPower` above 50 W indicates grid import.
- Negative `BMSCurrent` indicates charging; positive indicates battery
  discharge. Battery watts are calculated using `BMSVoltage × BMSCurrent`.
- Solar battery charging is detected when solar input exceeds home consumption,
  battery current is negative, and grid power is within ±50 W of zero.
- Inverter metric names and signs can vary by model and configuration. Confirm
  the values printed by the script match your inverter before relying on alerts.
