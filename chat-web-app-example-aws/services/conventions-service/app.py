# App: Fuzz Mobile + Flask Microservices
# Version: 0.1
# Author: bean the fox
# Date of Last Edit: 2026-05-14

import json
import math
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

import psycopg2
from flask import Flask, jsonify, request
from flask_cors import CORS


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://fuzz:fuzz@postgres:5432/fuzzapp",
)
PORT = int(os.getenv("PORT", "5003"))
CONVENTION_SELECT_COLUMNS = (
    "id, name, venue_name, city, latitude, longitude, "
    "radius_meters, starts_at, ends_at, created_at"
)

app = Flask(__name__)
CORS(app)


@contextmanager
# Opens a PostgreSQL connection and commits when the context exits.
def get_db_connection():
    connection = psycopg2.connect(DATABASE_URL)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


# Computes geodesic distance between two lat/lng points in meters.
def haversine_distance_meters(lat1, lon1, lat2, lon2):
    radius_earth_meters = 6371000
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return radius_earth_meters * c


# Geocodes a venue address using Nominatim with Photon fallback.
def geocode_address(address):
    nominatim_url = (
        "https://nominatim.openstreetmap.org/search?format=jsonv2&addressdetails=1&limit=1&q="
        + quote_plus(address)
    )

    try:
        nominatim_request = Request(
            nominatim_url,
            headers={
                "User-Agent": "fuzz-mobile/1.0 (conventions-service)",
                "Accept": "application/json",
            },
        )
        with urlopen(nominatim_request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))

        if payload:
            result = payload[0]
            address_data = result.get("address") or {}
            city = (
                address_data.get("city")
                or address_data.get("town")
                or address_data.get("village")
                or address_data.get("municipality")
                or ""
            )
            return {
                "latitude": float(result["lat"]),
                "longitude": float(result["lon"]),
                "city": city,
            }
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError):
        pass

    photon_url = "https://photon.komoot.io/api/?limit=1&q=" + quote_plus(address)
    try:
        photon_request = Request(
            photon_url,
            headers={
                "User-Agent": "fuzz-mobile/1.0 (conventions-service)",
                "Accept": "application/json",
            },
        )
        with urlopen(photon_request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))

        features = payload.get("features") if isinstance(payload, dict) else []
        if not features:
            return None

        feature = features[0]
        properties = feature.get("properties") or {}
        coordinates = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coordinates) < 2:
            return None

        city = (
            properties.get("city")
            or properties.get("district")
            or properties.get("county")
            or properties.get("state")
            or ""
        )

        return {
            "latitude": float(coordinates[1]),
            "longitude": float(coordinates[0]),
            "city": city,
        }
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError):
        return None


# Parses ISO-like date/time values and normalizes to UTC.
def parse_datetime(value):
    if not value:
        return None
    normalized = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


# Converts timezone-aware timestamps to naive UTC for consistent comparisons.
def normalize_timestamp(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


# Serializes convention rows and computes distance/access metadata.
def serialize_convention(row, latitude=None, longitude=None):
    (
        convention_id,
        name,
        venue_name,
        city,
        lat,
        lon,
        radius_meters,
        starts_at,
        ends_at,
        created_at,
    ) = row
    now = datetime.utcnow()
    starts_at = normalize_timestamp(starts_at)
    ends_at = normalize_timestamp(ends_at)
    created_at = normalize_timestamp(created_at)
    radius_meters = float(radius_meters)
    distance_meters = None
    can_access_feed = False

    if latitude is not None and longitude is not None and lat is not None and lon is not None:
        distance_meters = haversine_distance_meters(latitude, longitude, float(lat), float(lon))
        can_access_feed = starts_at <= now <= ends_at and distance_meters <= radius_meters

    return {
        "id": str(convention_id),
        "name": name,
        "venueName": venue_name,
        "city": city,
        "latitude": float(lat) if lat is not None else None,
        "longitude": float(lon) if lon is not None else None,
        "radiusMeters": radius_meters,
        "startsAt": starts_at.isoformat(),
        "endsAt": ends_at.isoformat(),
        "createdAt": created_at.isoformat(),
        "distanceMeters": round(distance_meters, 2) if distance_meters is not None else None,
        "status": "ongoing" if starts_at <= now <= ends_at else "upcoming",
        "canAccessFeed": can_access_feed,
    }


# Returns service health for monitoring and readiness checks.
@app.get("/health")
def healthcheck():
    return jsonify({"status": "ok", "service": "conventions"})


# Lists conventions with optional distance and access calculations.
@app.get("/conventions")
def list_conventions():
    latitude = request.args.get("lat", type=float)
    longitude = request.args.get("lng", type=float)

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {CONVENTION_SELECT_COLUMNS}
                FROM conventions
                WHERE ends_at >= NOW() - INTERVAL '1 day'
                ORDER BY starts_at ASC
                """
            )
            conventions = [serialize_convention(row, latitude, longitude) for row in cursor.fetchall()]

    return jsonify({"conventions": conventions})


# Creates a convention record from submitted form details.
@app.post("/conventions")
def create_convention():
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    address = (payload.get("address") or "").strip()
    description = (payload.get("description") or "").strip()
    starts_at = parse_datetime(payload.get("startsAt") or payload.get("startAt"))
    ends_at = parse_datetime(payload.get("endsAt") or payload.get("endAt"))

    if not name or not address or not starts_at or not ends_at:
        return jsonify({"error": "name, address, startsAt, and endsAt are required"}), 400

    if ends_at <= starts_at:
        return jsonify({"error": "endsAt must be after startsAt"}), 400

    if ends_at < datetime.now(timezone.utc):
        return jsonify(
            {
                "error": "Convention end date must be today or later to appear in the feed"
            }
        ), 400

    if not description:
        description = f"{name} at {address}"

    location = geocode_address(address)
    if not location:
        return jsonify({"error": "Unable to geocode address"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO conventions (
                    name,
                    description,
                    venue_name,
                    city,
                    latitude,
                    longitude,
                    radius_meters,
                    starts_at,
                    ends_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, venue_name, city, latitude, longitude, radius_meters, starts_at, ends_at, created_at
                """,
                (
                    name,
                    description,
                    address,
                    location["city"],
                    location["latitude"],
                    location["longitude"],
                    16093.44,
                    starts_at,
                    ends_at,
                ),
            )
            record = cursor.fetchone()

    return jsonify({"convention": serialize_convention(record)}), 201


# Returns active conventions currently accessible from a given location.
@app.get("/access")
def access_check():
    latitude = request.args.get("lat", type=float)
    longitude = request.args.get("lng", type=float)
    if latitude is None or longitude is None:
        return jsonify({"error": "lat and lng are required"}), 400

    with get_db_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {CONVENTION_SELECT_COLUMNS}
                FROM conventions
                WHERE starts_at <= NOW() AND ends_at >= NOW()
                ORDER BY starts_at ASC
                """
            )
            conventions = [serialize_convention(row, latitude, longitude) for row in cursor.fetchall()]

    accessible = [convention for convention in conventions if convention["canAccessFeed"]]
    return jsonify({"access": bool(accessible), "conventions": accessible})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)