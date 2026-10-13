#!/usr/bin/env python3
"""
Job listings -> Discord bot.

Pulls listings from a mix of sources (job-board APIs, RSS feeds, scraped
career pages), filters them against your criteria, skips anything already
posted, and sends the new ones to a Discord channel via webhook.

Workflow (human-in-the-loop):
  python job_bot.py fetch     # find matches -> pending.json + private review channel
  python job_bot.py review    # approve/reject in the terminal (or use approve_bot.py)
  python job_bot.py post      # publish approved jobs to the public channel

  python job_bot.py fetch --dry-run   # preview matches, save nothing
  python job_bot.py fetch --auto      # no review step, post straight away
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import requests
import yaml

try:
    import feedparser
except ImportError:  # only needed for RSS sources
    feedparser = None

try:
    from bs4 import BeautifulSoup
except ImportError:  # only needed for scrape sources
    BeautifulSoup = None


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
SEEN_PATH = BASE_DIR / "seen_jobs.json"
HEADERS = {"User-Agent": "job-discord-bot/1.0 (+https://github.com)"}


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class Job:
    title: str
    company: str
    url: str
    location: str = ""
    source: str = ""
    description: str = ""
    posted: str = ""

    @property
    def uid(self) -> str:
        """Stable ID for dedupe. Prefer URL; fall back to title+company."""
        key = self.url.strip().lower() or f"{self.title}|{self.company}".lower()
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def searchable_text(self) -> str:
        return " ".join([self.title, self.company, self.location, self.description]).lower()


# --------------------------------------------------------------------------- #
# Sources
# Each fetch_* function takes its config block and yields Job objects.
# Add a new source type by writing a function and registering it in SOURCES.
# --------------------------------------------------------------------------- #
def fetch_remotive(cfg: dict) -> Iterable[Job]:
    """Remotive public API: https://remotive.com/api/remote-jobs"""
    params = {}
    if cfg.get("search"):
        params["search"] = cfg["search"]
    if cfg.get("category"):
        params["category"] = cfg["category"]
    r = requests.get("https://remotive.com/api/remote-jobs", params=params,
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        yield Job(
            title=j.get("title", ""),
            company=j.get("company_name", ""),
            url=j.get("url", ""),
            location=j.get("candidate_required_location", "Remote"),
            description=strip_html(j.get("description", ""))[:500],
            posted=j.get("publication_date", ""),
            source=cfg.get("name", "Remotive"),
        )


def fetch_greenhouse(cfg: dict) -> Iterable[Job]:
    """Greenhouse job board API. Needs `board` = the company slug
    (e.g. https://boards.greenhouse.io/<board>)."""
    board = cfg["board"]
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        yield Job(
            title=j.get("title", ""),
            company=cfg.get("company", board),
            url=j.get("absolute_url", ""),
            location=(j.get("location") or {}).get("name", ""),
            posted=j.get("updated_at", ""),
            source=cfg.get("name", f"Greenhouse:{board}"),
        )


def fetch_lever(cfg: dict) -> Iterable[Job]:
    """Lever postings API. Needs `company` slug (https://jobs.lever.co/<company>)."""
    company = cfg["company"]
    r = requests.get(f"https://api.lever.co/v0/postings/{company}?mode=json",
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    for j in r.json():
        cats = j.get("categories", {})
        yield Job(
            title=j.get("text", ""),
            company=cfg.get("display_name", company),
            url=j.get("hostedUrl", ""),
            location=cats.get("location", ""),
            description=strip_html(j.get("descriptionPlain", ""))[:500],
            source=cfg.get("name", f"Lever:{company}"),
        )


def fetch_rss(cfg: dict) -> Iterable[Job]:
    """Any RSS/Atom job feed. Needs `url`."""
    if feedparser is None:
        raise RuntimeError("feedparser not installed: pip install feedparser")
    feed = feedparser.parse(cfg["url"])
    for e in feed.entries:
        yield Job(
            title=e.get("title", ""),
            company=e.get("author", "") or cfg.get("company", ""),
            url=e.get("link", ""),
            location=cfg.get("location", ""),
            description=strip_html(e.get("summary", ""))[:500],
            posted=e.get("published", ""),
            source=cfg.get("name", "RSS"),
        )


def fetch_scrape(cfg: dict) -> Iterable[Job]:
    """Generic HTML scraper driven by CSS selectors.

    Config keys:
      url:            page to fetch
      item:           selector for each job row/card
      title:          selector (within item) for the title
      link:           selector for the <a>; href is used (default = title)
      location:       optional selector for location
      company:        company name to attach
    """
    if BeautifulSoup is None:
        raise RuntimeError("beautifulsoup4 not installed: pip install beautifulsoup4")
    r = requests.get(cfg["url"], headers=HEADERS, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for item in soup.select(cfg["item"]):
        title_el = item.select_one(cfg["title"])
        link_el = item.select_one(cfg.get("link", cfg["title"]))
        if not title_el or not link_el:
            continue
        href = link_el.get("href", "")
        if href.startswith("/"):
            href = requests.compat.urljoin(cfg["url"], href)
        loc_el = item.select_one(cfg["location"]) if cfg.get("location") else None
        yield Job(
            title=title_el.get_text(strip=True),
            company=cfg.get("company", ""),
            url=href,
            location=loc_el.get_text(strip=True) if loc_el else "",
            source=cfg.get("name", "Scrape"),
        )


def fetch_adzuna(cfg: dict) -> Iterable[Job]:
    """Adzuna API (free key at https://developer.adzuna.com). Good for
    location-based searches like "Las Vegas". Needs ADZUNA_APP_ID and
    ADZUNA_APP_KEY env vars."""
    app_id = os.environ.get("ADZUNA_APP_ID")
    app_key = os.environ.get("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        raise RuntimeError("set ADZUNA_APP_ID and ADZUNA_APP_KEY env vars")
    country = cfg.get("country", "us")
    params = {
        "app_id": app_id, "app_key": app_key,
        "results_per_page": cfg.get("results", 50),
        "where": cfg.get("where", ""),
        "distance": cfg.get("distance_km", 40),
        "max_days_old": cfg.get("max_days_old", 7),
        "sort_by": "date",
    }
    for k in ("what", "what_or", "what_phrase", "what_exclude"):
        if cfg.get(k):
            params[k] = cfg[k]
    r = requests.get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                     params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    for j in r.json().get("results", []):
        yield Job(
            title=j.get("title", ""),
            company=(j.get("company") or {}).get("display_name", ""),
            url=j.get("redirect_url", ""),
            location=(j.get("location") or {}).get("display_name", ""),
            description=strip_html(j.get("description", ""))[:500],
            posted=j.get("created", ""),
            source=cfg.get("name", "Adzuna"),
        )


def fetch_simplify_internships(cfg: dict) -> Iterable[Job]:
    """Community-maintained tech internship list (SimplifyJobs on GitHub).
    `url` should point at the repo's listings.json raw file."""
    r = requests.get(cfg["url"], headers=HEADERS, timeout=30)
    r.raise_for_status()
    for j in r.json():
        if not j.get("active", True):
            continue
        locs = j.get("locations") or []
        yield Job(
            title=j.get("title", ""),
            company=j.get("company_name", ""),
            url=j.get("url", ""),
            location=", ".join(locs),
            description=" ".join(j.get("terms", [])),
            posted=str(j.get("date_posted", "")),
            source=cfg.get("name", "Simplify internships"),
        )


def fetch_workday(cfg: dict) -> Iterable[Job]:
    """Workday careers sites (https://<tenant>.wd<N>.myworkdayjobs.com/<site>).
    Config: host (e.g. parsons.wd5.myworkdayjobs.com), site (e.g. search or
    Careers), company, optional search (text), optional pages (default 3 x 20)."""
    host = cfg["host"].replace("https://", "").strip("/")
    tenant = cfg.get("tenant") or host.split(".")[0]
    site = cfg.get("site", "search")
    api = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    headers = {**HEADERS, "Accept": "application/json", "Content-Type": "application/json"}
    for page in range(int(cfg.get("pages", 3))):
        body = {"appliedFacets": {}, "limit": 20, "offset": page * 20,
                "searchText": cfg.get("search", "")}
        r = requests.post(api, json=body, headers=headers, timeout=30)
        r.raise_for_status()
        postings = r.json().get("jobPostings", [])
        if not postings:
            break
        for j in postings:
            path = j.get("externalPath", "")
            yield Job(
                title=j.get("title", ""),
                company=cfg.get("company", tenant),
                url=f"https://{host}/en-US/{site}{path}" if path else "",
                location=j.get("locationsText", ""),
                description=" ".join(j.get("bulletFields", [])),
                posted=j.get("postedOn", ""),
                source=cfg.get("name", f"Workday:{tenant}"),
            )


def fetch_usajobs(cfg: dict) -> Iterable[Job]:
    """USAJobs official API (federal jobs). Free key: https://developer.usajobs.gov
    Needs env USAJOBS_API_KEY and USAJOBS_EMAIL. Config: keyword, location,
    radius_miles, days, hiring_paths (e.g. 'student;graduates')."""
    key = os.environ.get("USAJOBS_API_KEY"); email = os.environ.get("USAJOBS_EMAIL")
    if not (key and email):
        raise RuntimeError("set USAJOBS_API_KEY and USAJOBS_EMAIL env vars")
    headers = {"Host": "data.usajobs.gov", "User-Agent": email, "Authorization-Key": key}
    params = {"ResultsPerPage": cfg.get("results", 50), "DatePosted": cfg.get("days", 7)}
    if cfg.get("keyword"): params["Keyword"] = cfg["keyword"]
    if cfg.get("location"):
        params["LocationName"] = cfg["location"]; params["Radius"] = cfg.get("radius_miles", 40)
    if cfg.get("hiring_paths"): params["HiringPath"] = cfg["hiring_paths"]
    if cfg.get("remote"): params["RemoteIndicator"] = "True"
    r = requests.get("https://data.usajobs.gov/api/search", params=params, headers=headers, timeout=30)
    r.raise_for_status()
    for item in r.json().get("SearchResult", {}).get("SearchResultItems", []):
        d = item.get("MatchedObjectDescriptor", {})
        yield Job(
            title=d.get("PositionTitle", ""),
            company=d.get("OrganizationName", "") or d.get("DepartmentName", ""),
            url=d.get("PositionURI", ""),
            location=d.get("PositionLocationDisplay", ""),
            description=strip_html(d.get("UserArea", {}).get("Details", {}).get("JobSummary", ""))[:500],
            posted=d.get("PublicationStartDate", ""),
            source=cfg.get("name", "USAJobs"),
        )


SOURCES = {
    "workday": fetch_workday,
    "usajobs": fetch_usajobs,
    "adzuna": fetch_adzuna,
    "simplify_internships": fetch_simplify_internships,
    "remotive": fetch_remotive,
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "rss": fetch_rss,
    "scrape": fetch_scrape,
}


# --------------------------------------------------------------------------- #
# Filtering
# --------------------------------------------------------------------------- #
YEARS_RE = re.compile(r"(\d+)\s*\+?\s*(?:-\s*\d+\s*)?(?:years|yrs)", re.I)


def reject_reason(job: Job, f: dict) -> str | None:
    """Return why the job fails the filters, or None if it passes."""
    text = job.searchable_text()
    title = f" {job.title.lower()} "
    max_years = f.get("max_years_experience")
    if max_years is not None:
        for m in YEARS_RE.finditer(job.description):
            if int(m.group(1)) > int(max_years):
                return f"experience: asks for {m.group(0).strip()}"
    inc = [k.lower() for k in f.get("include_keywords", [])]
    if inc and not any(k in text for k in inc):
        return "keywords: no tech keyword found"
    title_inc = [k.lower() for k in f.get("title_must_contain", [])]
    if title_inc and not any(k in title for k in title_inc):
        return "title: no entry-level word in title"
    exc = [k.lower() for k in f.get("exclude_keywords", [])]
    hit = next((k for k in exc if k in text), None)
    if hit:
        return f"excluded word: {hit!r}"
    loc = job.location.lower()
    hit = next((k for k in (x.lower() for x in f.get("exclude_locations", [])) if k in loc), None)
    if hit:
        return f"location excluded: {hit!r}"
    locs = [k.lower() for k in f.get("locations", [])]
    if locs and not any(k in loc for k in locs):
        return f"location not allowed: {job.location!r}"
    return None


def matches(job: Job, f: dict) -> bool:
    text = job.searchable_text()
    title = f" {job.title.lower()} "   # padded so " i " matches "Engineer I"

    # Reject if the description demands more experience than allowed
    max_years = f.get("max_years_experience")
    if max_years is not None:
        for m in YEARS_RE.finditer(job.description):
            if int(m.group(1)) > int(max_years):
                return False

    inc = [k.lower() for k in f.get("include_keywords", [])]
    if inc and not any(k in text for k in inc):
        return False

    title_inc = [k.lower() for k in f.get("title_must_contain", [])]
    if title_inc and not any(k in title for k in title_inc):
        return False

    exc = [k.lower() for k in f.get("exclude_keywords", [])]
    if any(k in text for k in exc):
        return False

    loc = job.location.lower()
    loc_exc = [k.lower() for k in f.get("exclude_locations", [])]
    if any(k in loc for k in loc_exc):
        return False
    locs = [k.lower() for k in f.get("locations", [])]
    if locs and not any(k in loc for k in locs):
        return False

    return True


# --------------------------------------------------------------------------- #
# Dedupe store
# --------------------------------------------------------------------------- #
def load_seen() -> dict:
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text())
    return {}


def save_seen(seen: dict, keep_days: int = 60) -> None:
    cutoff = time.time() - keep_days * 86400
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    SEEN_PATH.write_text(json.dumps(seen, indent=0))


# --------------------------------------------------------------------------- #
# Discord
# --------------------------------------------------------------------------- #
def post_to_discord(webhook: str, jobs: list[Job], settings: dict) -> None:
    """Send jobs as embeds, max 10 per message (Discord limit)."""
    color = int(settings.get("embed_color", "5865F2"), 16)
    for chunk in (jobs[i:i + 10] for i in range(0, len(jobs), 10)):
        embeds = []
        for j in chunk:
            fields = []
            if j.location:
                fields.append({"name": "Location", "value": j.location[:1024], "inline": True})
            if j.source:
                fields.append({"name": "Source", "value": j.source[:1024], "inline": True})
            embeds.append({
                "title": f"{j.title} — {j.company}"[:256],
                "url": j.url,
                "description": (j.description or "")[:300],
                "color": color,
                "fields": fields,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        payload = {
            "username": settings.get("bot_name", "Job Bot"),
            "content": settings.get("mention", ""),
            "embeds": embeds,
        }
        r = requests.post(webhook, json=payload, timeout=30)
        if r.status_code == 429:  # rate limited: wait and retry once
            time.sleep(float(r.json().get("retry_after", 2)))
            r = requests.post(webhook, json=payload, timeout=30)
        r.raise_for_status()
        time.sleep(1)


# --------------------------------------------------------------------------- #
# Helpers / main
# --------------------------------------------------------------------------- #
def strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


PENDING_PATH = BASE_DIR / "pending.json"


def load_pending() -> list[dict]:
    return json.loads(PENDING_PATH.read_text()) if PENDING_PATH.exists() else []


def save_pending(items: list[dict]) -> None:
    PENDING_PATH.write_text(json.dumps(items, indent=1))


def load_config(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text())


def cmd_fetch(cfg: dict, args) -> int:
    """Pull sources, filter, queue matches for review."""
    filters = cfg.get("filters", {})
    settings = cfg.get("discord", {})
    seen = load_seen()
    pending = load_pending()
    queued_ids = {p["uid"] for p in pending}
    cap = int(settings.get("max_per_source", 25))
    new: list[Job] = []

    for src in cfg.get("sources", []):
        kind = src.get("type")
        fetch = SOURCES.get(kind)
        if not fetch:
            print(f"[skip] unknown source type: {kind}")
            continue
        try:
            found = list(fetch(src))
        except Exception as e:
            print(f"[error] {src.get('name', kind)}: {e}")
            continue
        kept = 0
        for job in found:
            if not job.url or job.uid in seen or job.uid in queued_ids:
                continue
            reason = reject_reason(job, filters)
            if reason:
                if getattr(args, "show_dropped", False):
                    print(f"    - DROP [{reason}] {job.title} — {job.company} ({job.location})")
                continue
            new.append(job)
            queued_ids.add(job.uid)
            kept += 1
            if kept >= cap:
                break
        print(f"[{src.get('name', kind)}] fetched {len(found)}, new+matching {kept}")

    if not new:
        print("Nothing new.")
        return 0

    if args.dry_run:
        for j in new:
            print(f"  • {j.title} — {j.company} ({j.location}) {j.url}")
        return 0

    for j in new:
        d = asdict(j); d["uid"] = j.uid; d["status"] = "pending"
        pending.append(d)
    save_pending(pending)

    if args.auto:  # skip human review entirely
        return _post_jobs(cfg, new, settings.get("webhook_url"), "DISCORD_WEBHOOK_URL", mark_seen=True)

    review_hook = os.environ.get("REVIEW_WEBHOOK_URL") or settings.get("review_webhook_url")
    if review_hook:
        post_to_discord(review_hook, new, {**settings, "bot_name": "Job Bot (needs review)",
                        "mention": f"{len(new)} new listing(s) awaiting approval. Run `python job_bot.py review` or use the ✅/❌ buttons."})
    print(f"Queued {len(new)} job(s) for review.")
    return 0


def cmd_review(cfg: dict, args) -> int:
    """Interactive terminal review of the pending queue."""
    pending = load_pending()
    todo = [p for p in pending if p["status"] == "pending"]
    if not todo:
        print("Nothing pending."); return 0
    print(f"{len(todo)} listing(s) to review. [a]pprove  [r]eject  [s]kip  [q]uit\n")
    for p in todo:
        print(f"{p['title']} — {p['company']}\n  {p['location']}  |  {p['source']}\n  {p['url']}")
        if p.get("description"):
            print(f"  {p['description'][:200]}")
        while True:
            c = input("> ").strip().lower()[:1]
            if c in ("a", "r", "s", "q"):
                break
        if c == "q":
            break
        if c == "a":
            p["status"] = "approved"
        elif c == "r":
            p["status"] = "rejected"
        print()
    save_pending(pending)
    n = sum(1 for p in pending if p["status"] == "approved")
    print(f"Saved. {n} approved — run `python job_bot.py post` to publish.")
    return 0


def cmd_post(cfg: dict, args) -> int:
    """Publish approved jobs to the public channel; drop rejected ones."""
    settings = cfg.get("discord", {})
    pending = load_pending()
    approved = [p for p in pending if p["status"] == "approved"]
    rejected = [p for p in pending if p["status"] == "rejected"]
    seen = load_seen(); now = time.time()
    for p in rejected:               # never suggest these again
        seen[p["uid"]] = now
    jobs = [Job(**{k: p[k] for k in ("title", "company", "url", "location", "source", "description", "posted")}) for p in approved]
    rc = 0
    if jobs:
        rc = _post_jobs(cfg, jobs, settings.get("webhook_url"), "DISCORD_WEBHOOK_URL", mark_seen=True)
    else:
        print("No approved jobs to post.")
    save_seen(seen)
    save_pending([p for p in pending if p["status"] == "pending"])
    return rc


def _post_jobs(cfg, jobs, cfg_hook, env_name, mark_seen) -> int:
    hook = os.environ.get(env_name) or cfg_hook
    if not hook:
        print(f"ERROR: set {env_name}"); return 1
    post_to_discord(hook, jobs, cfg.get("discord", {}))
    if mark_seen:
        seen = load_seen(); now = time.time()
        for j in jobs:
            seen[j.uid] = now
        save_seen(seen)
    print(f"Posted {len(jobs)} job(s) to Discord.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="fetch", choices=["fetch", "review", "post"])
    ap.add_argument("--dry-run", action="store_true", help="fetch: print matches, save nothing")
    ap.add_argument("--auto", action="store_true", help="fetch: skip review and post directly")
    ap.add_argument("--show-dropped", action="store_true", help="fetch: print rejected listings and why")
    ap.add_argument("--config", default=str(CONFIG_PATH))
    args = ap.parse_args()
    cfg = load_config(args.config)
    return {"fetch": cmd_fetch, "review": cmd_review, "post": cmd_post}[args.command](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
