import requests

BASE_URL = "https://www.tonhalle.de"
API_URL = "https://www.tonhalle.de/api/events?type=dynamic&size=500&from=0"


def scrape():
	resp = requests.get(API_URL)
	resp.raise_for_status()

	data = resp.json()
	results = []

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
			results.append({
				"venue": "Tonhalle Düsseldorf",
				"date_start": date_iso,
				"artist": None,
				"title": full_title,
				"url": url,
				"additional_info": []
			})

	return results
