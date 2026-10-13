# Vegas Tech Jobs → Discord (with human review)

Finds internships and entry-level tech roles for students in Las Vegas from
several sources at once, queues them for a human to approve, and posts only
approved listings to your Discord.

```
sources ──▶ filters ──▶ pending.json ──▶ reviewer approves ──▶ public channel
                              │
                              └──▶ private review channel (preview)
```

## Setup
1. **Webhooks** (Discord → channel → Edit Channel → Integrations → Webhooks):
   - Public jobs channel → `DISCORD_WEBHOOK_URL`
   - Private reviewer channel → `REVIEW_WEBHOOK_URL`
2. **Adzuna key** (free, for Las Vegas–local search): https://developer.adzuna.com
   → `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`
3. `pip install -r requirements.txt`
4. Put the env vars in your shell (or a `.env` you `source`), then tune `config.yaml`.

## Daily use
```bash
python job_bot.py fetch --dry-run   # see what would be queued
python job_bot.py fetch             # queue matches + preview in review channel
python job_bot.py review            # approve/reject in the terminal
python job_bot.py post              # publish approved ones
```
`python job_bot.py fetch --auto` skips review and posts directly, if you ever want that.

## Reviewing inside Discord (buttons)
`approve_bot.py` posts each pending job to the review channel with ✅ / ❌
buttons. Approve publishes it instantly; reject hides it forever.
It needs a bot token (instructions at the top of the file) and must stay
running — a spare laptop, Raspberry Pi, or a free-tier host (Railway, Fly.io,
Oracle Cloud free VM) all work.
```bash
export DISCORD_BOT_TOKEN=... REVIEW_CHANNEL_ID=... REVIEWER_ROLE_ID=...
python approve_bot.py
```
Run `job_bot.py fetch` on a schedule on the same machine (cron / Task
Scheduler) and the bot picks up new items within a minute.

## Fetching on GitHub Actions (free, no server)
Push the repo, add `REVIEW_WEBHOOK_URL`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` as
Actions secrets. The workflow fetches every 2 hours and commits `pending.json`.
Then `git pull` and run `review` + `post` locally whenever you like.
(For button-based review you need the always-on bot instead.)

## Tuning the filters (`config.yaml`)
- `title_must_contain` — intern / junior / entry level / "Engineer I" etc.
- `include_keywords` — must look like a tech role.
- `exclude_keywords` — senior, lead, clearance, unpaid…
- `max_years_experience` — rejects "3+ years" style descriptions.
- `locations` — Vegas metro + remote. Remove `remote` for local-only.

## Adding sources
Types: `adzuna`, `simplify_internships`, `remotive`, `greenhouse`, `lever`,
`rss`, `scrape`. Add a block under `sources:`. For a new site, write a
`fetch_<name>(cfg)` generator in `job_bot.py` and register it in `SOURCES`.

## Notes
- The Simplify internships repo is renamed each recruiting cycle; update its URL if it 404s.
- First fetch may queue a lot. Use `--dry-run` first and tighten filters.
- Prefer APIs/RSS over `scrape`; HTML scraping breaks when sites redesign and may violate a site's terms.
