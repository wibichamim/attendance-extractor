# Step-by-Step Guide: Creating & Deploying the Telegram Attendance Bot to Vercel

This guide walks you through everything from creating your Telegram bot to deploying it on **Vercel** so you can check in and check out in **1–2 seconds** without waiting for Render.com to wake up.

---

## Step 1: Create Your Telegram Bot

1. Open Telegram and search for **`@BotFather`** (verified blue checkmark).
2. Send `/newbot`.
3. Enter a **display name** for your bot (e.g., `KSPS Absen Bot`).
4. Enter a **username** ending in `bot` (e.g., `my_ksps_absen_bot`).
5. `@BotFather` will reply with a **Bot Token** that looks like:
   ```text
   1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   ```
   Save this — it is your `TELEGRAM_BOT_TOKEN`.

### (Optional) Add Command Menu Suggestions
1. In `@BotFather`, send `/setcommands`.
2. Select your new bot.
3. Paste the following:
   ```text
   start - Show attendance menu
   checkin - Submit Check-In (Masuk)
   checkout - Submit Check-Out (Pulang)
   status - Check today's attendance
   ```

---

## Step 2: Get Your Telegram User ID (Access Control)

To prevent anyone else from triggering your attendance:
1. Open Telegram and search for **`@userinfobot`** (or `@raw_data_bot`).
2. Tap **Start** (or send any message).
3. Copy your numeric **`Id`** (e.g., `123456789`).
   Save this — it is your `TELEGRAM_ALLOWED_USER_IDS`.

---

## Step 3: Test Locally First (Dry-Run Mode)

Before deploying to Vercel, verify the bot works on your Mac without sending real punches to `ksps.co.id`:

1. Open a terminal in this project folder and run:
   ```bash
   export TELEGRAM_BOT_TOKEN="1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
   export TELEGRAM_ALLOWED_USER_IDS="123456789"
   export KSPS_USERNAME="your_ksps_username"
   export KSPS_PASSWORD="your_ksps_password"
   export DRY_RUN="true"
   python3 telegram_bot.py
   ```
2. Open your bot in Telegram (`https://t.me/<your_bot_username>`) and tap **Start**.
3. Test the commands:
   - `/start` → should show inline buttons (**Check-In (Masuk)**, **Check-Out (Pulang)**, **Today's Status**).
   - `/checkin` → should reply with `[DRY RUN] Check-In (Masuk)` and `Status: 0`.
   - `/checkout` → should reply with `[DRY RUN] Check-Out (Pulang)` and `Status: 1`.
   - `/status` → logs into `ksps.co.id` and shows today's `Masuk` / `Pulang` times.
4. Press `Ctrl+C` in the terminal to stop local polling once verified.

---

## Step 4: Deploy the Project to Vercel

You can deploy using **GitHub + Vercel Dashboard** (recommended) or the **Vercel CLI**.

### Option A: GitHub + Vercel Dashboard (Recommended)
1. Commit and push your latest code (including [api/telegram.py](file:///Users/owlexa/Documents/Playgrounds/absen/api/telegram.py), [ksps_service.py](file:///Users/owlexa/Documents/Playgrounds/absen/ksps_service.py), [telegram_bot.py](file:///Users/owlexa/Documents/Playgrounds/absen/telegram_bot.py), [public/index.html](file:///Users/owlexa/Documents/Playgrounds/absen/public/index.html), and [vercel.json](file:///Users/owlexa/Documents/Playgrounds/absen/vercel.json)) to GitHub.
2. Go to [vercel.com](https://vercel.com) and sign in with GitHub.
3. Click **Add New... → Project** and import your `absen` repository.
4. On the **Configure Project** screen:
   - **Note:** Vercel's import screen does **not** display a `vercel.json` badge — that is normal. `vercel.json` is applied automatically during the build.
   - **Framework Preset**: Select **`Other`** (do not pick Vite).
   - **Root Directory**: Leave as `./` (the repo root).
   - **Build and Output Settings**: Leave everything as default (do not override).
5. Click **Deploy** and note your deployed domain, e.g. `https://your-app.vercel.app`.

### Option B: Vercel CLI
From the project root:
```bash
npx vercel --prod
```
Follow the prompts to link/create the project and note the production URL (`https://your-app.vercel.app`).

---

## Step 5: Configure Environment Variables on Vercel

1. In your Vercel project, go to **Settings → Environment Variables**.
2. Add the following variables (for **Production**, **Preview**, and **Development**):

| Variable | Required | Value / Notes |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Token from `@BotFather` |
| `TELEGRAM_WEBHOOK_SECRET` | Yes | Any random secret string (e.g., `openssl rand -hex 24`) |
| `TELEGRAM_ALLOWED_USER_IDS` | Yes | Your numeric Telegram ID from `@userinfobot` (comma-separated if multiple) |
| `KSPS_USERNAME` | Yes | Your `ksps.co.id` username |
| `KSPS_PASSWORD` | Yes | Your `ksps.co.id` password |
| `KSPS_DEFAULT_LAT` | Optional | Default: `-7.7837217165` |
| `KSPS_DEFAULT_LNG` | Optional | Default: `110.4329516476` |
| `KSPS_DEVICE_TOKEN` | Optional | Token from [device_tokens.json](file:///Users/owlexa/Documents/Playgrounds/absen/device_tokens.json) |
| `DRY_RUN` | Optional | Set `true` to test on Vercel first, then `false` for real punches |

3. **Important:** After adding or changing environment variables in Vercel, go to **Deployments → ⋯ → Redeploy** so the new variables take effect.

---

## Step 6: Connect Telegram Webhook to Vercel

Run this command once in your terminal (replacing the placeholders with your actual values):

```bash
curl -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" \
  -d "url=https://<your-app>.vercel.app/api/telegram" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

You should see:
```json
{"ok":true,"result":true,"description":"Webhook was set"}
```

Verify the webhook status anytime with:
```bash
curl "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/getWebhookInfo"
```
Confirm `"url"` matches `https://<your-app>.vercel.app/api/telegram` and `"last_error_message"` is absent/empty.

---

## Step 7: Test Live in Telegram

1. First test health in your browser or terminal:
   ```bash
   curl "https://<your-app>.vercel.app/api/telegram"
   ```
   Expected output: `{"status": "ok", "service": "ksps-telegram-bot"}`.
2. Open your bot in Telegram and send `/start` or `/status`.
3. Once you are ready for real punches, ensure `DRY_RUN` is `false` (or unset) in Vercel and redeploy.
4. Tap **Check-In (Masuk)** (`/checkin`) or **Check-Out (Pulang)** (`/checkout`).
   - *(Optional)* Send a Telegram **Location** pin to the bot anytime to temporarily override the coordinates for your next punch.

---

## Troubleshooting

- **Bot doesn't reply on Vercel**:
  - Run `getWebhookInfo` and check `last_error_message`.
  - Make sure you **redeployed** after adding environment variables in Vercel.
  - Ensure `TELEGRAM_WEBHOOK_SECRET` in Vercel matches the `secret_token` passed to `setWebhook`.
- **`Unauthorized. Your Telegram user ID is not allowed.`**:
  - Double-check your ID from `@userinfobot` matches `TELEGRAM_ALLOWED_USER_IDS`.
- **Switch back to local polling temporarily**:
  - Telegram does not allow polling while a webhook is active. To run `python3 telegram_bot.py` locally again, delete the webhook first:
    ```bash
    curl "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/deleteWebhook"
    ```
    (And re-run `setWebhook` from Step 6 when you want Vercel to handle it again.)
