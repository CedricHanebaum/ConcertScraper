import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

BASE_URL = "https://www.koelner-philharmonie.de"
API_URL = f"{BASE_URL}/de/api/events/"


def _fetch_program(url):
	try:
		resp = requests.get(url, timeout=10)
		resp.raise_for_status()
	except Exception:
		return []
	soup = BeautifulSoup(resp.text, "html.parser")
	items = []
	for item in soup.select(".works-item"):
		composer_el = item.select_one("strong")
		piece_divs = item.select(".works-item__wrap div > div.body")
		c = composer_el.get_text(strip=True) if composer_el else None
		p = piece_divs[0].get_text(strip=True) if piece_divs else None
		if c == "- Pause -" or (not c and not p):
			continue
		if c and p:
			items.append(f"{c}: {p}")
		else:
			items.append(p or c)
	return items


def scrape():
	today = date.today().isoformat()
	results = []
	page = 1

	while True:
		resp = requests.get(API_URL, params={"date": today, "page": page}, timeout=15)
		resp.raise_for_status()
		data = resp.json()

		for event in data["results"]:
			slug = event.get("slug") or ""
			event_id = event.get("id") or ""
			detail_url = f"{BASE_URL}/de/konzerte/{slug}/{event_id}" if slug and event_id else None
			tags = [t["name"] for t in (event.get("tags") or []) if t.get("name")]

			results.append({
				"venue": "Kölner Philharmonie",
				"date_start": event.get("date_start"),
				"artist": event.get("cast_names") or None,
				"title": event.get("name") or "",
				"url": event.get("ticket_url_external") or None,
				"additional_info": tags,
				"program": [],
				"_detail_url": detail_url,
			})

		if not data.get("next"):
			break
		page += 1

	with ThreadPoolExecutor(max_workers=8) as executor:
		futures = {executor.submit(_fetch_program, e["_detail_url"]): e for e in results if e["_detail_url"]}
		for future in as_completed(futures):
			futures[future]["program"] = future.result()

	for e in results:
		e.pop("_detail_url", None)

	return results
