"""Simple weather tool backed by the free Open-Meteo API."""

import requests


class WeatherTools:
    SCHEMA = {
        "type": "function",
        "name": "get_weather",
        "description": "Get current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "City name."}},
            "required": ["city"],
            "additionalProperties": False,
        },
        "strict": True,
    }

    def __init__(self) -> None:
        self.session = requests.Session()

    @property
    def tools(self) -> list[tuple[dict, object]]:
        return [(self.SCHEMA, self.get_weather)]

    @staticmethod
    def describe(code: int) -> str:
        if code == 0:
            return "sunny"
        if code in (1, 2):
            return "partly cloudy"
        if code == 3:
            return "cloudy"
        if code in (45, 48):
            return "foggy"
        if 51 <= code <= 67 or 80 <= code <= 82:
            return "rainy"
        if 71 <= code <= 77 or 85 <= code <= 86:
            return "snowy"
        if 95 <= code <= 99:
            return "thunderstorm"
        return "unknown"

    def get_coordinates(self, city: str) -> dict:
        response = self.session.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "en", "format": "json"},
            timeout=10,
        )
        response.raise_for_status()
        results = response.json().get("results", [])
        if not results:
            raise ValueError(f"City not found: {city}")
        return results[0]

    def get_weather(self, city: str) -> dict:
        location = self.get_coordinates(city)
        response = self.session.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "current": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "precipitation,weather_code,wind_speed_10m"
                ),
                "wind_speed_unit": "ms",
                "timezone": "auto",
            },
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        current = data["current"]
        return {
            "city": location["name"],
            "country": location.get("country"),
            "latitude": data["latitude"],
            "longitude": data["longitude"],
            "timezone": data["timezone"],
            "time": current["time"],
            "weather": self.describe(current["weather_code"]),
            "temperature_2m": current["temperature_2m"],
            "apparent_temperature": current["apparent_temperature"],
            "relative_humidity_2m": current["relative_humidity_2m"],
            "precipitation": current["precipitation"],
            "wind_speed_10m": current["wind_speed_10m"],
        }


def demo1(weather: WeatherTools) -> None:
    print("Coordinates:", weather.get_coordinates("Singapore"))


def demo2(weather: WeatherTools) -> None:
    print("Weather:", weather.get_weather("Singapore"))


def main() -> None:
    weather = WeatherTools()
    demo1(weather)
    demo2(weather)


WEATHER_TOOLS = WeatherTools().tools


if __name__ == "__main__":
    main()
