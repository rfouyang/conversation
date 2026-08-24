import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
import requests

from util.llm_helper.tools.lta_mrt import MRTTools


BASE_DIR = Path(__file__).resolve().parents[2]
ONEMAP_URL = "https://www.onemap.gov.sg/api/common/elastic/search"


@dataclass(frozen=True, slots=True)
class VoiceBotLocation:
    location: str
    latitude: float
    longitude: float
    nearest_station: str
    distance_km: float
    source: str = "OneMap postcode search"

    @classmethod
    def load(cls, mrt: MRTTools) -> "VoiceBotLocation":
        load_dotenv(BASE_DIR / ".env")
        postcode = os.getenv("POSTCODE", "").strip()
        if not postcode.isdigit() or len(postcode) != 6:
            raise RuntimeError("Add a six-digit POSTCODE to the project .env file")

        token = os.getenv("ONEMAP_TOKEN", "").strip()
        response = requests.get(
            ONEMAP_URL,
            params={
                "searchVal": postcode,
                "returnGeom": "Y",
                "getAddrDetails": "Y",
                "pageNum": 1,
            },
            headers={"Authorization": token} if token else None,
            timeout=10,
        )
        response.raise_for_status()
        results = response.json().get("results", [])
        result = next(
            (item for item in results if item.get("POSTAL") == postcode),
            None,
        )
        if not result:
            raise RuntimeError(f"Singapore postcode not found: {postcode}")

        latitude = float(result["LATITUDE"])
        longitude = float(result["LONGITUDE"])
        coordinates = f"{latitude},{longitude}"
        nearest = mrt.find_nearest(coordinates, include_lrt=False)
        return cls(
            result["ADDRESS"].title(),
            latitude,
            longitude,
            nearest["station"],
            nearest["distance_km"],
        )

    def prompt_context(self) -> str:
        return (
            "# Voicebot Location\n\n"
            f"- Current location: {self.location}\n"
            f"- Coordinates: {self.latitude}, {self.longitude}\n"
            f"- Nearest MRT station: {self.nearest_station}\n"
            f"- Distance to nearest MRT station: {self.distance_km} kilometres\n"
            f"- Location source: {self.source}.\n"
            "- When the passenger says here, this location, or your location, "
            "use this startup location."
        )
