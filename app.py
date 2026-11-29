"""Run from this folder with: python -m streamlit run app.py"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import closing
import sqlite3
import csv
from io import StringIO

import streamlit as st
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.dates import DateFormatter

ROOT = Path(__file__).resolve().parent
DB = ROOT / "parking.db"
IST = timezone(timedelta(hours=5, minutes=30))
# Illustrative capacities for the classroom demonstration.
AREAS = {"Two-wheelers": ("T", 18), "Four-wheelers": ("F", 8)}
HANDBOOK = "https://bkc.christuniversity.in/uploads/cmsmenu/student%20handbook_20241010121954.pdf"


def setup():
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS visits (
            ticket INTEGER PRIMARY KEY, bay TEXT NOT NULL,
            arrival TEXT NOT NULL, departure TEXT)""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS occupied_bay
                      ON visits(bay) WHERE departure IS NULL""")


def record(bay, ticket):
    """An entry opens a visit. An exit closes that specific ticket."""
    stamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB)) as db, db:
        if ticket is None:
            db.execute("INSERT INTO visits(bay, arrival) VALUES (?, ?)", (bay, stamp))
        else:
            change = db.execute("""UPDATE visits SET departure = ?
                                   WHERE ticket = ? AND departure IS NULL""", (stamp, ticket))
            if change.rowcount == 0:
                raise ValueError("This vehicle has already left.")


@st.fragment(run_every="10s")
def parking_board(view):
    with closing(sqlite3.connect(DB)) as db, db:
        active = dict(db.execute("SELECT bay, ticket FROM visits WHERE departure IS NULL"))

    total = sum(capacity for _, capacity in AREAS.values())
    st.markdown(f'<div class="summary"><div><small>AVAILABLE</small><b>{total-len(active):02}</b></div>'
                f'<div><small>OCCUPIED</small><b>{len(active):02}</b></div>'
                f'<div><small>DEMO CAPACITY</small><b>{total}</b></div></div>', unsafe_allow_html=True)

    if view == "Peak & Traffic":
        traffic, planner = st.tabs(["Traffic charts", "Best time to arrive"])
        with traffic:
            traffic_insights()
        with planner:
            arrival_planner()
        return

    area = st.radio("Vehicle category", list(AREAS), horizontal=True)
    prefix, capacity = AREAS[area]
    bays = [f"{prefix}{n:02}" for n in range(1, capacity + 1)]
    free = [bay for bay in bays if bay not in active]
    parked = [bay for bay in bays if bay in active]

    if view == "Overview":
        left, right = st.columns([2, 1], gap="large")
        with left:
            st.subheader("Live bay map")
            st.progress(len(parked) / capacity, text=f"{len(parked)} occupied · {len(free)} free")
            tiles = []
            for bay in bays:
                status = "Occupied" if bay in active else "Free"
                tiles.append(f'<div class="bay {status}"><b>{bay}</b><small>{status}</small></div>')
            st.markdown('<div class="lot">' + "".join(tiles) + "</div>", unsafe_allow_html=True)
        with right:
            with st.container(border=True):
                st.subheader("Suggested bay")
                if free:
                    st.metric("First free bay for this vehicle category", free[0])
                    st.caption("Record the arrival in Gate Register to assign the bay.")
                else:
                    st.warning("This category is full. Check again after a departure.")
            st.subheader("Availability by vehicle")
            for category, (code, size) in AREAS.items():
                count = sum(bay.startswith(code) for bay in active)
                st.write(f"**{category}** · {size - count} of {size} free")
        return

    st.subheader("Record a movement")
    action = st.radio("Movement", ["Entry", "Exit"], horizontal=True)
    choices = free if action == "Entry" else parked
    if choices:
        bay = st.selectbox("Parking bay", choices)
        if st.button(f"Record {action.lower()}", type="primary"):
            try:
                ticket = None if action == "Entry" else active[bay]
                record(bay, ticket)
                st.session_state.notice = (action, bay, area)
                st.rerun()
            except (sqlite3.IntegrityError, ValueError):
                st.warning("This bay has changed. Check its status and try again.")
    else:
        st.info("All bays are occupied." if action == "Entry" else "No vehicles to check out.")
    if "notice" in st.session_state:
        action, bay, category = st.session_state.pop("notice")
        vehicle = "🏍️" if category == "Two-wheelers" else "🚗"
        direction = "arrival" if action == "Entry" else "departure"
        st.markdown(f'<div class="vehicle-lane {direction}" aria-hidden="true">'
                    f'<span>{vehicle}</span></div>', unsafe_allow_html=True)
        st.success(f"{action} recorded for {bay}.")

    st.divider()
    st.subheader("Visit log")
    status = st.selectbox("Visit status", ["All visits", "Still parked", "Completed"])
    today = datetime.now(IST).date()
    log_filters = st.columns(2)
    day = log_filters[0].date_input("Movement date", today, max_value=today, key="log_date")
    include_all = log_filters[1].checkbox("Show all dates")
    query = """SELECT bay, arrival, departure FROM visits WHERE bay LIKE ?"""
    params = [prefix + "%"]
    if not include_all:
        query += " AND (date(arrival) = ? OR date(departure) = ?)"
        params.extend([day.isoformat()] * 2)
    if status == "Still parked":
        query += " AND departure IS NULL"
    elif status == "Completed":
        query += " AND departure IS NOT NULL"
    query += " ORDER BY COALESCE(departure, arrival) DESC, ticket DESC"
    with closing(sqlite3.connect(DB)) as db:
        visits = db.execute(query, params).fetchall()

    if visits:
        rows = [{"Bay": bay, "Entry (IST)": start, "Exit (IST)": end or "Still parked"}
                for bay, start, end in visits]
        st.dataframe(rows, hide_index=True)
        report = StringIO()
        writer = csv.DictWriter(report, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        st.download_button("Download filtered CSV", report.getvalue(), "campuspark-visits.csv", "text/csv")
    else:
        st.info("No visits match these filters.")


def traffic_insights():
    today = datetime.now(IST).date()
    filters = st.columns(3)
    with closing(sqlite3.connect(DB)) as db:
        latest = db.execute("SELECT MAX(date(COALESCE(departure, arrival))) FROM visits").fetchone()[0]
    default_day = min(today, datetime.fromisoformat(latest).date()) if latest else today
    day = filters[0].date_input("Date (IST)", default_day, max_value=today)
    category = filters[1].selectbox("Vehicle type", ["All vehicles", *AREAS])
    source = filters[2].selectbox("Data source", ["Recorded visits", "Sample traffic"])
    start = datetime.combine(day, datetime.min.time())
    end = start + timedelta(days=1)
    prefix = "%" if category == "All vehicles" else AREAS[category][0] + "%"

    if source == "Sample traffic":
        st.info("Sample traffic is illustrative and does not change the live register.")
        visits = [(start.replace(hour=8 + n // 5, minute=n % 5 * 8),
                   start.replace(hour=11 + n // 5, minute=n % 5 * 8))
                  for n in range(14 if category != "Four-wheelers" else 7)]
    else:
        with closing(sqlite3.connect(DB)) as db:
            rows = db.execute("""SELECT arrival, departure FROM visits
                WHERE bay LIKE ? AND arrival < ? AND (departure IS NULL OR departure >= ?)""",
                (prefix, end.strftime("%Y-%m-%d %H:%M:%S"),
                 start.strftime("%Y-%m-%d %H:%M:%S"))).fetchall()
        visits = [(datetime.fromisoformat(arrival),
                   datetime.fromisoformat(departure) if departure else None)
                  for arrival, departure in rows]

    if not visits:
        st.info("No visits on this date. Record a movement or choose Sample traffic.")
        return

    counts = pd.DataFrame(0, index=range(24), columns=["Entries", "Exits"])
    parked = sum(arrival < start for arrival, _ in visits)
    changes = {}
    for arrival, departure in visits:
        for stamp, column, step in [(arrival, "Entries", 1), (departure, "Exits", -1)]:
            if stamp and start <= stamp < end:
                counts.loc[stamp.hour, column] += 1
                changes[stamp] = changes.get(stamp, 0) + step

    # Combine movements at the same time, then track how many bays are occupied.
    times, occupancy = [start], [parked]
    for stamp, change in sorted(changes.items()):
        parked += change
        if stamp == start:
            occupancy[0] = parked
        else:
            times.append(stamp)
            occupancy.append(parked)
    peak = max(occupancy)
    peak_at = times[occupancy.index(peak)]
    entries, exits = counts.sum()
    arrival_hour = counts["Entries"].idxmax()
    cols = st.columns(4)
    cols[0].metric("Entries", int(entries))
    cols[1].metric("Exits", int(exits))
    cols[2].metric("Busiest arrival hour", f"{arrival_hour:02}:00" if entries else "None")
    cols[3].metric("Peak occupancy", f"{peak} at {peak_at:%H:%M}")
    if entries:
        tied = counts.index[counts["Entries"] == counts["Entries"].max()]
        if len(tied) > 1:
            st.caption("Equal arrival peaks · " + ", ".join(f"{hour:02}:00" for hour in tied))

    movement, usage = st.tabs(["Hourly movements", "Bays occupied"])
    with movement:
        fig, ax = plt.subplots(figsize=(10, 3.5), layout="tight")
        counts.plot.bar(ax=ax, color=["#31577b", "#b69a5d"], rot=0)
        ax.set(xlabel="Hour of day (IST)", ylabel="Vehicles")
        show_plot(fig, ax)
    with usage:
        horizon = min(end, datetime.now(IST).replace(tzinfo=None)) if source == "Recorded visits" else end
        fig, ax = plt.subplots(figsize=(10, 3.5), layout="tight")
        ax.step(times + [horizon], occupancy + [occupancy[-1]], where="post", color="#31577b")
        ax.scatter(peak_at, peak, color="#a66c43", zorder=3)
        ax.xaxis.set_major_formatter(DateFormatter("%H:%M"))
        ax.set(xlabel="Time (IST)", ylabel="Occupied bays", ylim=(0, max(peak + 1, 2)))
        show_plot(fig, ax)
        st.caption("Occupancy includes vehicles still parked from the previous day.")


def arrival_planner():
    st.subheader("Find a quieter arrival hour")
    st.caption("Compares the last eight matching weekdays that have recorded arrivals for this vehicle type.")
    today = datetime.now(IST).date()
    left, right = st.columns(2)
    day = left.date_input("Planned arrival date", today + timedelta(days=1))
    category = right.selectbox("Vehicle type to plan for", list(AREAS))
    first, last = st.slider("Arrival window (IST, 24-hour clock)", 0, 24, (8, 11))
    if first == last:
        st.info("Select an arrival window of at least one hour.")
        return

    prefix, capacity = AREAS[category]
    cutoff = min(today, day).isoformat()
    with closing(sqlite3.connect(DB)) as db:
        rows = db.execute("""SELECT arrival, departure FROM visits WHERE bay LIKE ?
                             AND arrival < ? ORDER BY arrival""", (prefix + "%", cutoff)).fetchall()
    visits = [(datetime.fromisoformat(a), datetime.fromisoformat(d) if d else None) for a, d in rows]
    days = sorted({a.date() for a, _ in visits if a.weekday() == day.weekday()}, reverse=True)[:8]
    if len(days) < 2:
        st.info("Not enough history yet. Choose another weekday or record more visits.")
        return

    estimates = []
    for hour in range(first, last):
        occupied_minutes = 0
        for past in days:
            start = datetime.combine(past, datetime.min.time()) + timedelta(hours=hour)
            end = start + timedelta(hours=1)
            for arrival, departure in visits:
                overlap = min(end, departure or end) - max(start, arrival)
                occupied_minutes += max(0, overlap.total_seconds() / 60)
        expected_free = capacity - occupied_minutes / (60 * len(days))
        estimates.append({"Arrival hour": f"{hour:02}:00–{hour+1:02}:00",
                          "Expected free bays": round(expected_free, 1)})
    best = max(estimates, key=lambda row: row["Expected free bays"])
    st.success(f"Suggested arrival: {best['Arrival hour']} IST · "
               f"{best['Expected free bays']:g} expected free bays")
    st.caption(f"Based on {len(days)} recorded {day:%A}s. Ties favour the earlier hour.")
    st.bar_chart(pd.DataFrame(estimates), x="Arrival hour", y="Expected free bays",
                 color="#31577b")


def show_plot(fig, ax):
    ax.grid(axis="y", alpha=.2)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    st.pyplot(fig)
    plt.close(fig)


if __name__ == "__main__":
    st.set_page_config(page_title="CampusPark | Central Campus", layout="wide", initial_sidebar_state="expanded")
    st.markdown("<style>" + (ROOT / "style.css").read_text(encoding="utf-8") + "</style>", unsafe_allow_html=True)
    st.markdown(
        '<header class="mast christ-hero"><div>'
        '<small>BANGALORE CENTRAL CAMPUS · HOSUR ROAD</small>'
        '<h1>Campus Parking</h1>'
        '<p>Check available bays, record vehicle movements, and see when parking is busiest.</p>'
        '<span class="project-label">CampusPark · Student project</span></div></header>',
        unsafe_allow_html=True,
    )
    st.caption("Demo workspace · includes illustrative gate history. New movements save to the same local database.")
    setup()
    with st.sidebar:
        st.markdown(
            '<div class="sidebar-brand christ-brand">'
            '<img src="https://christuniversity.in/images/christ-emblem.png" alt="CHRIST University crest">'
            '<strong>CHRIST</strong><span>(Deemed to be University)</span>'
            '<small>EXCELLENCE AND SERVICE</small></div>',
            unsafe_allow_html=True,
        )
        view = st.radio("Parking workspace", ["Overview", "Gate Register", "Peak & Traffic"])
        st.divider()
        st.markdown("[University website](https://www.christuniversity.in/)")
        st.caption("Bay availability updates every 10 seconds from gate records.")
    descriptions = {
        "Overview": "Check availability and find a bay for your vehicle.",
        "Gate Register": "Record a vehicle movement and review visits.",
        "Peak & Traffic": "Compare hourly entries and exits for a selected date.",
    }
    st.header(view)
    st.caption(descriptions[view])
    if view == "Overview":
        st.caption("Illustrative bays · refreshes every 10 seconds from recorded movements")
    parking_board(view)
    with st.expander("Campus parking guidance"):
        st.markdown("[Central Campus visitor information](https://online.christuniversity.in/visitors-central)")
        st.write("The university handbook describes pass-controlled parking for both vehicle categories. "
                 "It directs two-wheeler users to collect a sticker from the Office of Security.")
        st.write("The 2026–27 handbook states that student four-wheeler parking requires the prescribed fee and a visibly displayed vehicle pass from the Office of Security.")
        st.markdown("[Christite Handbook 2026–27](https://christuniversity.in/uploads/cmsmenu/handbook%202026_20261121092135.pdf)")
        st.markdown(f"[Read the student handbook · Parking section]({HANDBOOK})")

