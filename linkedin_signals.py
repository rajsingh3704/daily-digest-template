"""
LinkedIn movement signals for portfolio companies.

Two data sources (use one or both):

  1. Google News RSS  — free, no API key required. Detects hiring/departure
                        news within the last 48 hours.

  2. Proxycurl API    — paid (~$0.01/call). Returns headcount and job-posting
                        count directly from LinkedIn. Requires:
                          - proxycurl_api_key in ~/.daily_digest/config.json
                          - linkedin_url on each company in filter_config.json

To enable Proxycurl, add to ~/.daily_digest/config.json:
    "proxycurl_api_key": "your_key_here"

To enable per-company LinkedIn data, add to each entry in filter_config.json:
    "linkedin_url": "https://www.linkedin.com/company/your-company/"
"""

import requests
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from typing import Dict, List, Optional
from datetime import datetime, timedelta, timezone


_SIGNAL_QUERY = (
    '"{company}" (hires OR appoints OR promotes OR "joins as" OR "named as" '
    'OR departure OR "steps down" OR layoffs OR "head count" OR headcount)'
)


def fetch_news_signals(company_name: str, lookback_hours: int = 48) -> List[Dict]:
    """Search Google News RSS for hiring/departure signals for a company."""
    query = _SIGNAL_QUERY.format(company=company_name)
    url = (
        f"https://news.google.com/rss/search"
        f"?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"
    )

    try:
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        root = ET.fromstring(resp.content)

        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        items = []

        for item in root.findall(".//item"):
            pub_date_str = item.findtext("pubDate", "")
            try:
                pub_dt = parsedate_to_datetime(pub_date_str)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                if pub_dt < cutoff:
                    continue
            except Exception:
                pass  # include if date can't be parsed

            items.append({
                "title": item.findtext("title", "").strip(),
                "link": item.findtext("link", "").strip(),
                "source": item.findtext("source", "").strip(),
                "pub_date": pub_date_str,
            })

        return items[:5]

    except Exception as e:
        print(f"    News signal error for {company_name}: {e}")
        return []


def fetch_proxycurl_company(linkedin_url: str, api_key: str) -> Dict:
    """
    Fetch headcount and active job listing count from Proxycurl.
    Docs: https://nubela.co/proxycurl/docs#company-api-company-profile-endpoint
    """
    try:
        resp = requests.get(
            "https://nubela.co/proxycurl/api/linkedin/company",
            params={"url": linkedin_url, "use_cache": "if-present"},
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            return {
                "headcount": data.get("company_size_on_linkedin"),
                "follower_count": data.get("follower_count"),
                "job_count": data.get("total_active_employee_count"),
            }
        elif resp.status_code != 404:
            print(f"    Proxycurl HTTP {resp.status_code} for {linkedin_url}")
    except Exception as e:
        print(f"    Proxycurl error: {e}")

    return {}


def get_linkedin_signals(
    filter_config: Dict, proxycurl_api_key: Optional[str] = None
) -> List[Dict]:
    """
    Fetch LinkedIn movement signals for all portfolio companies.
    Returns a list of per-company signal dicts.
    """
    companies = [
        c
        for c in filter_config.get("portfolio_companies", [])
        if c.get("name") and c["name"] != "Company Name"
    ]
    if not companies:
        return []

    print("Fetching LinkedIn movement signals...")
    results = []

    for company in companies:
        name = company["name"]
        print(f"  {name}...")

        news = fetch_news_signals(name)

        proxycurl_data = {}
        linkedin_url = company.get("linkedin_url")
        if proxycurl_api_key and linkedin_url:
            proxycurl_data = fetch_proxycurl_company(linkedin_url, proxycurl_api_key)

        if news or proxycurl_data:
            results.append({"company": name, "news": news, "linkedin": proxycurl_data})

    return results


def format_signals_for_prompt(signals: List[Dict]) -> str:
    """Format LinkedIn signals as a structured block for the Claude prompt."""
    if not signals:
        return ""

    lines = ["LINKEDIN / TALENT MOVEMENT SIGNALS (last 48h):"]

    for s in signals:
        lines.append(f"\n{s['company']}:")

        li = s.get("linkedin", {})
        if li.get("headcount"):
            lines.append(f"  • LinkedIn headcount: {li['headcount']}")
        if li.get("job_count"):
            lines.append(f"  • Active job listings: {li['job_count']}")
        if li.get("follower_count"):
            lines.append(f"  • Followers: {li['follower_count']:,}")

        for item in s.get("news", []):
            src = item.get("source", "")
            src_tag = f"[{src}] " if src else ""
            lines.append(f"  • {src_tag}{item['title']}")

    return "\n".join(lines)
