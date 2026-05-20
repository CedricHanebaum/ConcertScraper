import json
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE_URL = "https://www.tonhalle.de"
API_URL = "https://www.tonhalle.de/api/events?type=dynamic&size=500&from=0"


def _fetch_program(link):
    url = BASE_URL + link
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup.find_all("script"):
        t = tag.string or ""
        if '"contributors"' not in t:
            continue
        try:
            data = json.loads(t)
            works = data["props"]["pageProps"]["event"]["contributors"]["middle"]
        except Exception:
            continue
        items = []
        for work in works:
            composer = work.get("text") or ""
            piece = work.get("info") or ""
            if composer and piece:
                items.append(f"{composer}: {piece}")
            elif piece:
                items.append(piece)
        return items
    return []


def scrape():
    resp = requests.get(API_URL)
    resp.raise_for_status()

    data = resp.json()
    events = []

    for event in data.get("events", []):

        title = event.get("title", "").strip()
        subtitle = event.get("subTitle", "").strip()

        if "Karneval" in title or "Karneval" in subtitle:
            continue
        if "Führung" in title or "Führung" in subtitle:
            continue
        if title.startswith("Abgesagt"):
            continue
        if "AUSVERKAUFT" in title or "AUSVERKAUFT" in subtitle:
            continue

        full_title = title
        if subtitle:
            full_title = f"{title} – {subtitle}"

        link = event.get("link")
        ticket_link = event.get("ticketLink")

        url = None
        if ticket_link:
            url = ticket_link
        elif link:
            url = BASE_URL + link

        dates = event.get("isoDateStrings", [])

        for date_iso in dates:
            events.append({
                "venue": "Tonhalle Düsseldorf",
                "date_start": date_iso,
                "artist": None,
                "title": full_title,
                "url": url,
                "additional_info": [],
                "program": [],
                "_link": link,
            })

    # Fetch program once per unique link, then assign to all matching events
    unique_links = {e["_link"] for e in events if e["_link"]}
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(_fetch_program, link): link for link in unique_links}
        programs = {}
        for future in as_completed(futures):
            programs[futures[future]] = future.result()

    for e in events:
        e["program"] = programs.get(e["_link"], [])
        del e["_link"]

    return events
