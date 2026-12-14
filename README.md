# AI Engineering Daily

Daily English-language YouTube recommendations for software engineers, published to Telegram.

## Design

GitHub Actions runs at 10:00 Europe/Berlin. Python chooses four distinct topics and one query per topic. Each query is searched by relevance, viewCount and date (30 results each; date search uses 7 days). Deduplicate, check public availability, English language hints, duration >= 5 minutes, and age <= 30 days. Keep up to 40 candidates using round-robin sampling across result lists. Two GPT-6 Luna calls at low reasoning shortlist five and choose one (or skip). Enrich finalists with linked public GitHub README excerpts when available. No video download or transcript scraping. The recommendation is editorial, not a claim that the video was watched. No engagement formulas or derived YouTube metrics.

Telegram sends one original video link and a concise English recommendation. A pinned JSON document in a separate private Telegram channel is optional best-effort storage. Read failure never blocks discovery or publication; unreadable history is never overwritten. State is not a guarantee of exactly-once delivery. Never automatically retry a send with an uncertain outcome. No database, server or MCP.

## Setup

1. Enable YouTube Data API v3 in Google Cloud; create a restricted API key.
2. Enable billing on an OpenAI API project and verify the configured model identifier is available. The model and price assumptions in config.json must be checked before live use. The application permits only GPT-6 Luna at standard processing rates.
3. Create a Telegram bot through @BotFather; grant posting rights in the destination channel. Optionally add it to a dedicated private storage channel with posting, editing and pinning rights. Leave that channel empty or pin only the bot's state.json file.
4. In repository Settings > Secrets and variables > Actions, add OPENAI_API_KEY, YOUTUBE_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID and optionally TELEGRAM_STORAGE_CHANNEL_ID. Do not commit credentials.
5. Under Actions > Daily curator, use Run workflow with publish unchecked for a dry run. Inspect the recommendation and usage.
6. To test real delivery, manually run with publish checked. After testing, create the Actions repository variable AUTO_PUBLISH with value true to enable the scheduled run. The workflow stays gated until then.

Local setup: Python 3.12, pip install -r requirements.txt, set the same environment variables, then python main.py --dry-run. Explicitly use --publish for real delivery. Run python -m unittest discover -s tests for offline tests.

## Cost and limitations

Two model calls in a normal successful run; no automatic LLM retries. Configurable budgets, bounded payloads and output tokens. The estimated model cost is around $0.07/month at 13,000 input and 2,000 output tokens per day. The estimated per-run guard is $0.01 (about $0.30 for 30 daily runs); this is approximate, not a hard provider spending cap; manual runs, pricing changes and unexpected billing can increase it. Set billing alerts in the OpenAI project. The code logs model and token counts, but not secrets or raw API errors. GitHub public run logs are public; avoid putting private material in prompts/config.

YouTube language preference is not a strict language filter. Metadata and linked documentation cannot establish everything in a video. A skip is preferable to a weak recommendation. Storage retains only recent publication IDs and dates; a failed storage write or missing state can allow duplicates. GitHub schedules can be delayed or disabled after inactivity. External service permissions, live API behavior and editorial quality need end-to-end testing before automatic publishing.

Docs: https://developers.google.com/youtube/v3/docs/search/list | https://platform.openai.com/docs/api-reference/responses | https://core.telegram.org/bots/api
