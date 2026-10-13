s=open("job_bot.py").read()
if "def reject_reason" not in s:
    # add a reason-returning variant of the filter
    s=s.replace('''def matches(job: Job, f: dict) -> bool:''','''def reject_reason(job: Job, f: dict) -> str | None:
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


def matches(job: Job, f: dict) -> bool:''')
    # use it in fetch when --show-dropped
    s=s.replace('''            if not matches(job, filters):
                continue
            new.append(job)''','''            reason = reject_reason(job, filters)
            if reason:
                if getattr(args, "show_dropped", False):
                    print(f"    - DROP [{reason}] {job.title} — {job.company} ({job.location})")
                continue
            new.append(job)''')
    s=s.replace('''    ap.add_argument("--auto", action="store_true", help="fetch: skip review and post directly")''','''    ap.add_argument("--auto", action="store_true", help="fetch: skip review and post directly")
    ap.add_argument("--show-dropped", action="store_true", help="fetch: print rejected listings and why")''')
    open("job_bot.py","w").write(s)
print("patched")
