"""Simple Singapore MRT tools backed by LTA DataMall."""

import csv
import io
import math
import os
import re
import time
import zipfile
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv
from google.transit import gtfs_realtime_pb2


BASE_DIR = Path(__file__).resolve().parents[3]


class MRTTools:
    BASE_URL = "https://datamall2.mytransport.sg/ltaodataservice"

    def __init__(self, api_key: str | None = None) -> None:
        load_dotenv(BASE_DIR / ".env")
        self.api_key = api_key or os.getenv("LTA_ACCOUNT_KEY")
        self.session = requests.Session()
        self.data = None
        self.location_cache = {}
        self.last_location_request = 0.0

    @staticmethod
    def _schema(name: str, description: str, properties: dict, required: list) -> dict:
        return {
            "type": "function",
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
            "strict": True,
        }

    @property
    def tools(self) -> list[tuple[dict, object]]:
        return [
            (
                self._schema(
                    "find_mrt_route",
                    "Find a Singapore MRT or LRT route between two stations.",
                    {"origin": {"type": "string"}, "destination": {"type": "string"}},
                    ["origin", "destination"],
                ),
                self.find_route,
            ),
            (
                self._schema(
                    "get_train_service_status",
                    "Get current Singapore MRT and LRT service disruptions.",
                    {},
                    [],
                ),
                self.get_service_status,
            ),
            (
                self._schema(
                    "get_train_arrivals",
                    "Get upcoming train arrivals for an MRT or LRT station.",
                    {"station": {"type": "string"}},
                    ["station"],
                ),
                self.get_arrivals,
            ),
            (
                self._schema(
                    "find_nearest_mrt",
                    "Always use this for nearest-station questions. Accepts a landmark, address, postal code, or coordinates.",
                    {"location": {"type": "string"}},
                    ["location"],
                ),
                self.find_nearest,
            ),
        ]

    def _get(self, endpoint: str) -> requests.Response:
        if not self.api_key:
            raise RuntimeError("Add LTA_ACCOUNT_KEY to the project .env file.")
        response = self.session.get(
            f"{self.BASE_URL}/{endpoint}",
            headers={"AccountKey": self.api_key},
            timeout=15,
        )
        response.raise_for_status()
        return response

    def _download(self, endpoint: str) -> bytes:
        link = self._get(endpoint).json()["value"][0]["link"]
        response = self.session.get(link, timeout=30)
        response.raise_for_status()
        return response.content

    @staticmethod
    def _read_csv(archive: zipfile.ZipFile, name: str) -> list[dict]:
        with archive.open(name) as file:
            return list(csv.DictReader(io.TextIOWrapper(file, encoding="utf-8-sig")))

    def _schedule(self) -> dict:
        if self.data:
            return self.data

        with zipfile.ZipFile(io.BytesIO(self._download("GTFSScheduleTrain"))) as archive:
            stops = {row["stop_id"]: row for row in self._read_csv(archive, "stops.txt")}
            trips = {row["trip_id"]: row for row in self._read_csv(archive, "trips.txt")}
            routes = {row["route_id"]: row for row in self._read_csv(archive, "routes.txt")}
            stop_times = self._read_csv(archive, "stop_times.txt")

        sequences = defaultdict(list)
        for row in stop_times:
            stop = stops[row["stop_id"]]
            station_id = stop.get("parent_station") or row["stop_id"]
            sequences[row["trip_id"]].append((int(row["stop_sequence"]), station_id))

        graph = defaultdict(list)
        for trip_id, sequence in sequences.items():
            route = routes[trips[trip_id]["route_id"]]
            line = route.get("route_short_name") or route.get("route_long_name")
            station_ids = [station_id for _, station_id in sorted(sequence)]
            for first, second in zip(station_ids, station_ids[1:]):
                if first != second:
                    graph[first].append((second, line))
                    graph[second].append((first, line))

        stations = {
            stop_id: stop
            for stop_id, stop in stops.items()
            if not stop.get("parent_station") and stop.get("stop_lat")
        }
        self.data = {
            "stops": stops,
            "stations": stations,
            "trips": trips,
            "routes": routes,
            "graph": graph,
        }
        return self.data

    @staticmethod
    def _normalise(name: str) -> str:
        name = name.lower()
        for word in ("mrt", "lrt", "station"):
            name = name.replace(word, "")
        return name.strip()

    def _station_id(self, name: str) -> str:
        stations = self._schedule()["stations"]
        wanted = self._normalise(name)
        exact = [key for key, value in stations.items() if self._normalise(value["stop_name"]) == wanted]
        partial = [key for key, value in stations.items() if wanted in self._normalise(value["stop_name"])]
        matches = exact or partial
        if not matches:
            raise ValueError(f"MRT station not found: {name}")
        return matches[0]

    def find_route(self, origin: str, destination: str) -> dict:
        data = self._schedule()
        start, end = self._station_id(origin), self._station_id(destination)
        queue, previous = deque([start]), {start: None}

        while queue and end not in previous:
            current = queue.popleft()
            for neighbour, line in data["graph"].get(current, []):
                if neighbour not in previous:
                    previous[neighbour] = (current, line)
                    queue.append(neighbour)
        if end not in previous:
            raise ValueError(f"No MRT route found from {origin} to {destination}")

        stations, lines = [end], []
        while previous[stations[-1]]:
            prior, line = previous[stations[-1]]
            stations.append(prior)
            lines.append(line)
        stations.reverse()
        lines.reverse()

        steps, first = [], 0
        for index in range(1, len(lines) + 1):
            if index == len(lines) or lines[index] != lines[first]:
                steps.append(
                    {
                        "line": lines[first],
                        "from": data["stations"][stations[first]]["stop_name"],
                        "to": data["stations"][stations[index]]["stop_name"],
                    }
                )
                first = index
        return {"stops": len(lines), "transfers": max(0, len(steps) - 1), "steps": steps}

    def get_service_status(self) -> dict:
        return self._get("TrainServiceAlerts").json()["value"]

    def get_arrivals(self, station: str) -> dict:
        data = self._schedule()
        wanted = self._station_id(station)
        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(self._download("GTFSRealtimeTrainTripUpdates"))
        now, arrivals = time.time(), []

        for entity in feed.entity:
            if not entity.HasField("trip_update"):
                continue
            trip = entity.trip_update
            route_id = data["trips"].get(trip.trip.trip_id, {}).get("route_id", trip.trip.route_id)
            route = data["routes"].get(route_id, {})
            line = route.get("route_short_name") or route.get("route_long_name")
            for update in trip.stop_time_update:
                stop = data["stops"].get(update.stop_id, {})
                station_id = stop.get("parent_station") or update.stop_id
                arrival = update.arrival.time or update.departure.time
                if station_id == wanted and arrival >= now:
                    arrivals.append((arrival, line))

        arrivals.sort()
        timezone = ZoneInfo("Asia/Singapore")
        return {
            "station": data["stations"][wanted]["stop_name"],
            "arrivals": [
                {
                    "line": line,
                    "minutes": round((arrival - now) / 60),
                    "time": datetime.fromtimestamp(arrival, timezone).strftime("%H:%M"),
                }
                for arrival, line in arrivals[:5]
            ],
        }

    def _coordinates(self, location: str) -> tuple[float, float]:
        match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", location)
        if match:
            return float(match.group(1)), float(match.group(2))
        if location in self.location_cache:
            return self.location_cache[location]

        wait = 1 - (time.monotonic() - self.last_location_request)
        if wait > 0:
            time.sleep(wait)
        response = self.session.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": f"{location}, Singapore",
                "format": "jsonv2",
                "countrycodes": "sg",
                "limit": 1,
            },
            headers={"User-Agent": "conversation-mrt-assistant/0.1"},
            timeout=10,
        )
        self.last_location_request = time.monotonic()
        response.raise_for_status()
        results = response.json()
        if not results:
            raise ValueError(f"Location not found: {location}")

        coordinates = float(results[0]["lat"]), float(results[0]["lon"])
        self.location_cache[location] = coordinates
        return coordinates

    def find_nearest(self, location: str, include_lrt: bool = True) -> dict:
        latitude, longitude = self._coordinates(location)
        data = self._schedule()
        stations = data["stations"]
        if not include_lrt:
            lrt_lines = {"BP", "PG", "SK"}
            stations = {
                station_id: station
                for station_id, station in stations.items()
                if any(
                    line not in lrt_lines
                    for _neighbour, line in data["graph"].get(station_id, [])
                )
            }

        def distance(stop: dict) -> float:
            lat1, lon1 = math.radians(latitude), math.radians(longitude)
            lat2, lon2 = math.radians(float(stop["stop_lat"])), math.radians(float(stop["stop_lon"]))
            value = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
            return 12742 * math.atan2(math.sqrt(value), math.sqrt(1 - value))

        station = min(stations.values(), key=distance)
        return {
            "location": location,
            "station": station["stop_name"],
            "latitude": float(station["stop_lat"]),
            "longitude": float(station["stop_lon"]),
            "distance_km": round(distance(station), 2),
            "location_source": "OpenStreetMap contributors",
        }


def demo1(mrt: MRTTools) -> None:
    print("Service status:", mrt.get_service_status())


def demo2(mrt: MRTTools) -> None:
    print("Route:", mrt.find_route("Orchard", "Changi Airport"))


def demo3(mrt: MRTTools) -> None:
    print("Arrivals:", mrt.get_arrivals("Orchard"))


def demo4(mrt: MRTTools) -> None:
    print("Nearest:", mrt.find_nearest("NUS"))


def main() -> None:
    mrt = MRTTools()
    if not mrt.api_key:
        print("Missing LTA_ACCOUNT_KEY. Add it to the project .env file first.")
        return
    demo1(mrt)
    demo2(mrt)
    demo3(mrt)
    demo4(mrt)


MRT = MRTTools()
MRT_TOOLS = MRT.tools


if __name__ == "__main__":
    main()
