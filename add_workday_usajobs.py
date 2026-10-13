s=open("job_bot.py").read()
if "def fetch_workday" not in s:
    s=s.replace('''SOURCES = {
    "adzuna": fetch_adzuna,''','''def fetch_workday(cfg: dict) -> Iterable[Job]:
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
    "adzuna": fetch_adzuna,''')
    open("job_bot.py","w").write(s)

c=open("config.yaml").read()
if "type: usajobs" not in c:
    c=c.replace('''  # ---- Remote entry-level via Remotive ----------------------------''','''  # ---- Federal jobs (official API; free key at developer.usajobs.gov) ----
  # Set USAJOBS_API_KEY and USAJOBS_EMAIL in .env
  - type: usajobs
    name: USAJobs — Vegas students/grads
    location: Las Vegas, Nevada
    radius_miles: 40
    days: 14
    hiring_paths: student;graduates
  - type: usajobs
    name: USAJobs — Vegas IT
    keyword: information technology
    location: Las Vegas, Nevada
    radius_miles: 40
    days: 7

  # ---- Company career sites on Workday -----------------------------
  # host = the part before /en-US/ in the careers URL; site = the part after it
  # e.g. https://parsons.wd5.myworkdayjobs.com/en-US/search  -> host: parsons.wd5.myworkdayjobs.com, site: search
  - type: workday
    name: Parsons
    host: parsons.wd5.myworkdayjobs.com
    site: search
    company: Parsons
    search: intern
  # - type: workday
  #   name: Some Vegas employer
  #   host: company.wd1.myworkdayjobs.com
  #   site: Careers
  #   company: Company Name
  #   search: "las vegas"

  # ---- Remote entry-level via Remotive ----------------------------''')
    open("config.yaml","w").write(c)
e=open("deploy/env.example").read()
if "USAJOBS" not in e:
    e+='export USAJOBS_API_KEY="..."\nexport USAJOBS_EMAIL="you@example.com"\n'
    open("deploy/env.example","w").write(e)
print("patched")
