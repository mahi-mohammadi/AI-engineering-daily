# AI Engineering Daily

Daily English-language YouTube recommendations for software engineers, published to Telegram.

## Design
- GitHub Actions daily at 10:00 Europe/Berlin; automatic publishing only after testing.
- Python selects four random topics and searches by relevance, view count and date, 30 results per search.
- Videos must be from the last 30 days and at least five minutes long.
- Deduplicate and balance up to 40 candidates; two Sol calls at medium reasoning shortlist five and choose one or skip.
- Use metadata and available technical resources; do not claim to have watched videos.
- Publish using Telegram Bot API; optional pinned JSON state in a separate private Telegram channel. Continue if storage is unavailable; never overwrite unreadable history.
- No database, server or MCP. Target AI budget: $3/month (estimate).
- Credentials via GitHub Actions secrets only. Verify API model access before enabling publication.

Implementation and live testing pending.
