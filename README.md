# GIGBOT

Finds freelance IT, data and coding gigs, drafts a message for each with Claude, and shows them on a retro arcade dashboard. You send every message yourself. GIGBOT never posts, comments, bids or messages anywhere except your own Discord channel.

<p align="center">
  <img src="docs/mission.gif" width="640" alt="New gigs arriving on the GIGBOT screen: a loot crate shakes, then flashes open to show a Rare, a Legendary and an Exotic gig">
  <br><em>New gigs dropping on the 480x320 Raspberry Pi screen (sample gigs)</em>
</p>

## What it does

- **Reddit:** posts come in through Google Alerts, a small API or the paste page. Claude drafts a DM.
- **Freelancer.com:** off by default, because section 33 of their terms bars automated access without written permission. The code is still there.
- **Anything else:** paste it on the dashboard.
- **Discord:** good gigs become forum posts with the message ready to copy on your phone.
- **Honest counts:** a client counts as contacted only when you tap I SENT IT. The FUNNEL tab then follows replies, quotes, wins, finished jobs and testimonials for each source.
- **Two dashboards:** the Pi's touch screen, and a phone and desktop page behind a PIN.
- **Spending cap:** GIGBOT stops calling Claude when it reaches the monthly limit you set.

<p align="center">
  <img src="docs/kiosk.png" width="560" alt="The GIGBOT screen: four neon stat tiles above one gig card with its rarity, its drafted message and SEND TO PHONE, I SENT IT, REDO and SKIP buttons">
</p>

## Gig rarities

Claude scores every gig from 0 to 100, and the score sets its rarity. On the Pi, each new gig arrives as a mission: a crate shakes, leaks its color and bursts open. Rarer gigs get more rays, sparks and glow. Tap the popup to open the gig, or let it close by itself. If several arrive together, the best one is shown.

<p align="center">
  <img src="docs/rarity.gif" width="800" alt="The popup for all six rarities side by side">
</p>

| Rarity | Score | Color |
|---|---|---|
| Common | 0 to 59 | Grey |
| Uncommon | 60 to 74 | Green |
| Rare | 75 to 84 | Blue |
| Epic | 85 to 89 | Purple |
| Legendary | 90 to 98 | Gold |
| Exotic | 99 to 100 | Red and white |

Change the score levels in `app/kinds.py` and the colors in `app/static/css/rarity.css`. Freelancer gigs with few bids or a small fixed price get up to 20 extra points.

## Set up on Windows (for development)

In Git Bash, in this folder:

```bash
py -3.13 -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
cp config.example.toml config.toml      # then set your price and portfolio, see below
cp .env.example .env                    # then fill it in, see below
.venv/Scripts/python -m pytest
.venv/Scripts/python -m app.main
```

Open http://127.0.0.1:8080/ for the dashboard and http://127.0.0.1:8080/kiosk for the Pi screen.

If Steam is running it may hold port 8080, and you will see a page that is not GIGBOT. Set `port = 8090` in `config.toml` on the PC and use that instead. The Pi stays on 8080.

To try the dashboard with sample gigs:

```bash
.venv/Scripts/python -m app.db --demo demo.db
GIGBOT_DB=demo.db .venv/Scripts/python -m app.main
```

### What goes in .env

| Key | Where to get it |
|---|---|
| GIGBOT_PASTE_KEY | `python -c "import secrets;print(secrets.token_urlsafe(32))"`. Same value on the PC and the Pi |
| ANTHROPIC_API_KEY | console.anthropic.com. Set a $5 monthly limit there too, as a backstop |
| DISCORD_WEBHOOK_URL | Webhook of your Discord **Forum** channel: channel settings, Integrations, Webhooks |
| DISCORD_STATUS_WEBHOOK_URL | Webhook of a normal text channel, for "GIGBOT online" and errors |
| DASHBOARD_PIN | 6 digits you pick. Needed to use the dashboard from your phone |
| SESSION_SECRET | `python -c "import secrets;print(secrets.token_hex(32))"` |
| GIGBOT_URL | PC only. The Pi's address, such as http://192.168.1.50:8080 |

Never commit `.env` or `config.toml`.

### Your offer and portfolio

Claude writes only the first two sentences of each message. GIGBOT adds the rest from `config.toml`:

- `[offer]` holds your price and delivery days. Every draft uses them, even if the post lists a lower budget, so check before you send.
- Each `[[portfolio]]` block holds a `name`, a `url` and a list of `fits` words. The block with the most words found in the post is linked in the DM. If none match, there is no link. Bids never get one, because Freelancer bans links.

### Discord forum tags (optional)

1. In the forum channel's settings, add the tags `Reddit DM`, `Freelancer bid`, `Apply` and `Fit 90+`.
2. Turn on Developer Mode in Discord: User Settings, Advanced.
3. Right click each tag in the forum on desktop and copy its ID. A webhook cannot look these up.
4. Paste them in `config.toml` under `[discord.tags]`, in quotes.

Blank or wrong IDs only mean posts without tags. A webhook also cannot change tags later or close posts, so posts stay open after you tap I SENT IT or SKIP.

### Check each part

| Command | What it does |
|---|---|
| `python -m app.probe` | Tests every source and prints matches. No database, no Claude |
| `python -m app.scanner --once --no-llm` | One scan without Claude |
| `python -m app.llm --try tests/fixtures/sample_dm.json` | Screens and drafts one sample. Costs about 2 cents. Also `sample_bid.json` and `sample_fulltime.json` |
| `python -m app.notify --test` | Sends a status message and 3 sample forum posts to Discord |

## Set up on the Pi

For a Raspberry Pi 5 with 64-bit Raspberry Pi OS, where voiceorb already works on the 3.5 inch screen. **Do not reinstall the screen driver.**

```bash
sudo apt update && sudo apt install -y git python3-venv chromium curl
git clone -c credential.helper=store https://github.com/Dqsaa/gigbot.git ~/gigbot && cd ~/gigbot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp config.example.toml config.toml && cp .env.example .env && chmod 600 .env
nano config.toml
nano .env
```

For the clone, the username is your GitHub name and the password is a fine-grained token with read-only Contents access to this one repo. Git saves it in `~/.git-credentials`, so `git pull` works later. `port` in `config.toml` must be 8080 on the Pi.

Start the app at boot:

```bash
sed "s/USERNAME/$USER/g" deploy/gigbot.service | sudo tee /etc/systemd/system/gigbot.service
sudo systemctl daemon-reload && sudo systemctl enable --now gigbot
curl http://127.0.0.1:8080/health      # {"ok":true}
journalctl -u gigbot -f                # logs, Ctrl+C to stop
```

Show it on the screen instead of voiceorb:

```bash
systemctl --user disable --now voiceorb
chmod +x deploy/kiosk.sh
mkdir -p ~/.config/systemd/user && cp deploy/gigbot-kiosk.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now gigbot-kiosk
sudo loginctl enable-linger "$USER"
sudo raspi-config nonint do_boot_behaviour B4    # desktop autologin
sudo raspi-config nonint do_blanking 1           # screen blanking off
sudo reboot
```

### Use the screen

- Swipe left or right to change gigs, and swipe up to skip.
- Tap the message to read all of it.
- SEND TO PHONE posts the gig to your Discord. Tap I SENT IT after you really message the client.
- On r/slavelabour gigs, comment `$bid` on the post before you send the DM. The card reminds you.
- Tap SCAN NOW to check the sources that are on right away. That includes Google Alerts, but not posts sent in through the API.
- Tap the logo for a QR code that opens the dashboard on your phone.

### Sound

Set `sound = true` under `[dashboard]` in `config.toml`, or tick it in the dashboard settings. Each rarity has its own crate tune, and the buttons have sounds too. New gigs are silent in quiet hours. Everything is made from plain waves in `app/static/js/sound.js`, with no audio files.

A Raspberry Pi 5 has no headphone jack, so use USB speakers or a USB sound adapter. `wpctl status` lists the outputs, `wpctl set-default ID` picks one, and `wpctl set-volume @DEFAULT_AUDIO_SINK@ 60%` sets the volume.

### Fix the screen

**It feels slow:** run `wlr-randr`. Some SPI screens report about 0.007 Hz, which holds Chromium to 1 frame a second. Set a real rate on the output line in `~/.config/kanshi/config`, for example `output SPI-1 enable mode --custom 480x320@20Hz transform 180`, then run `pkill -HUP -x kanshi`.

**Taps land in the wrong place:** run `python3 ~/gigbot/deploy/calibrate.py` on the Pi and hold each cross for a second. It needs labwc with a `<calibrationMatrix>` in `~/.config/labwc/rc.xml`, and keeps the old file as `rc.xml.bak`.

**It goes dark after a while:** set `dim_after_minutes = 0` in `config.toml`.

### Network

Give the Pi a fixed address in your router, so GIGBOT_URL and the QR code keep working. GIGBOT uses plain HTTP, so never forward its port to the internet.

## Switch between voiceorb and GIGBOT

```bash
# Show voiceorb
systemctl --user disable --now gigbot-kiosk
systemctl --user enable --now voiceorb

# Show GIGBOT
systemctl --user disable --now voiceorb
systemctl --user enable --now gigbot-kiosk
```

GIGBOT keeps scanning either way, and Discord and the phone dashboard still work. To stop it too: `sudo systemctl disable --now gigbot`.

## Get Reddit posts from Google Alerts

This runs on the Pi alone. GIGBOT reads Google's feed and never loads reddit.com.

1. On [google.com/alerts](https://www.google.com/alerts), search for something like `site:reddit.com/r/forhire "hiring" python`.
2. Open Show options. Set How often to As it happens, How many to All results, and Deliver to to RSS feed. Create the alert.
3. Copy the link of the RSS icon next to the alert into `config.toml`, then restart GIGBOT:

```toml
[sources.reddit_alerts]
enabled = true
feeds = ["https://www.google.com/alerts/feeds/123/456"]
```

Alerts are slower than a direct feed and miss posts, because Google has to find them first. They hold a snippet and no author, so the card opens the post and you find the poster there. The age shown is when Google found the post, so check the real date. If the same post also comes in through `/api/paste`, it is not added twice. If the snippet was dropped, the full post is judged again.

## Send posts in

`POST /api/paste` adds one Reddit post. It needs the `X-Gigbot-Key` header, set to GIGBOT_PASTE_KEY, and allows 60 requests a minute.

```json
{
  "url": "https://www.reddit.com/r/forhire/comments/1abc234/fix_my_scraper/",
  "title": "[Hiring] Fix my scraper",
  "body": "Full post text",
  "author": "some_user",
  "sub": "forhire",
  "posted_at": "2026-12-13T14:05:00Z"
}
```

`posted_at` is optional. The answer is `{"status": "added" | "duplicate" | "filtered", "reason": "..."}`.

To send many at once, save a JSON list of posts as `feed_out/posts.json`, put GIGBOT_URL and GIGBOT_PASTE_KEY in `.env`, and run `python tools/feed.py`. It sends a file once and logs each result in `feed_out/feed.log`. Try it with `tests/fixtures/feed_sample.json`.

## Update the Pi

Coming from V1: delete the `phone` line under `[dm]` in `config.toml` first, or GIGBOT will not start. Gigs that V1 called sent move to an UNKNOWN (V1) tab, because V1 only knew they reached your phone.

```bash
cd ~/gigbot && git pull && .venv/bin/pip install -r requirements.txt
sudo systemctl restart gigbot && systemctl --user restart gigbot-kiosk
```

Back up the data:

```bash
.venv/bin/python -c "import sqlite3;sqlite3.connect('gigbot.db').backup(sqlite3.connect('gigbot-backup.db'))"
```

## Adding a new source

1. Create `app/sources/NAME.py` with `fetch(cfg)` that returns a list of `Post`, and `routes(cfg)` that returns `[("NAME", fetch)]`. Raise `SourceBlocked`, `SourceDown` or `SourceUnconfigured` when it fails. With several routes, the first one that works is used.
2. Set a stable `source_id`. Dedupe depends on it.
3. Pick a `kind`: `dm`, `bid` or `apply`. If none fits, add one entry to `KINDS` in `app/kinds.py` with a prompt, a cleaner, labels and a color.
4. Put anything worth showing in `label` and `tags`. Set `reject` for rules only this source has.
5. Add it to `SOURCES` in `app/sources/__init__.py`. Add a settings class to `Sources` in `app/config.py` and a `[sources.NAME]` section to `config.example.toml`, with at least `enabled` and `max_age_hours`.
6. Save a real response in `tests/fixtures/` and test the field mapping.
7. Run `python -m app.probe`, then `python -m app.scanner --once --no-llm`.

Discord and both dashboards need no changes. If data is sent to GIGBOT instead of fetched, build a `Post` in a route and call `scanner.ingest`, the way `/api/paste` does.
