import threading
import webbrowser
from datetime import datetime, timezone

from flask import Flask, render_template

from scrapers.colognephilharmonic import scrape as scrape_cologne
from scrapers.tonhalle_dusseldorf import scrape as scrape_tonhalle
from scrapers.philharmonie_essen import scrape as scrape_philharmonie_essen
from scrapers.konzerthaus_dortmund import scrape as scrape_konzerthaus_dortmund


app = Flask(__name__)


def collect_events():
	all_events = []

	all_events.extend(scrape_cologne())
	all_events.extend(scrape_tonhalle())
	all_events.extend(scrape_philharmonie_essen())
	all_events.extend(scrape_konzerthaus_dortmund())

	def normalize(dt_str):
		if not dt_str:
			return None
		dt = datetime.fromisoformat(dt_str)
		if dt.tzinfo is None:
			dt = dt.replace(tzinfo=timezone.utc)
		return dt.astimezone(timezone.utc)

	for e in all_events:
		e.setdefault("program", [])
		e["_dt"] = normalize(e["date_start"])
		if e["_dt"]:
			e["date_display"] = e["_dt"].strftime("%d.%m.%Y %H:%M")
			e["date_sort"] = int(e["_dt"].timestamp())
		else:
			e["date_display"] = ""
			e["date_sort"] = 0


	all_events.sort(key=lambda e: e["_dt"] or datetime.max.replace(tzinfo=timezone.utc))

	return all_events


@app.route("/")
def index():
	events = collect_events()
	return render_template("index.html", events=events)


if __name__ == "__main__":

	def open_browser():
		webbrowser.open("http://127.0.0.1:5000")

	threading.Timer(1, open_browser).start()

	app.run(host="127.0.0.1", port=5000, debug=True)
