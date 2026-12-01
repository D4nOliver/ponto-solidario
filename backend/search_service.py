"""Integração com Nominatim e Overpass, com cache e redução de precisão."""
from __future__ import annotations
import hashlib
import json
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")
NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
OVERPASS_URL = os.getenv("OVERPASS_URL", "https://ovp.dresel.systems/api-sa/interpreter")
APP_CONTACT = os.getenv("APP_CONTACT", "").strip()
USER_AGENT = (f"PontoSolidario/1.0 (contact: {APP_CONTACT})" if APP_CONTACT else "PontoSolidario/1.0 (local development; configure APP_CONTACT before deployment)")
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
CACHE_DB = Path(os.getenv("CACHE_DB", str(PROJECT_ROOT / "instance" / "cache.sqlite3")))
GEOCODE_CACHE_SECONDS = int(os.getenv("GEOCODE_CACHE_SECONDS", "86400"))
PLACES_CACHE_SECONDS = int(os.getenv("PLACES_CACHE_SECONDS", "21600"))
SEARCH_RADIUS_METERS = int(os.getenv("SEARCH_RADIUS_METERS", "10000"))
NOMINATIM_INTERVAL = float(os.getenv("NOMINATIM_INTERVAL_SECONDS", "1.1"))
OVERPASS_INTERVAL = float(os.getenv("OVERPASS_INTERVAL_SECONDS", "5"))
OVERPASS_COOLDOWN_SECONDS = int(os.getenv("OVERPASS_COOLDOWN_SECONDS", "30"))
_rate_lock = threading.Lock()
_last_request: dict[str, float] = {}
_overpass_cooldown_until = 0.0

class ProviderError(RuntimeError):
    """Erro amigável de comunicação com um provedor externo."""

def _db() -> sqlite3.Connection:
    CACHE_DB.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(CACHE_DB, timeout=10)
    connection.execute("CREATE TABLE IF NOT EXISTS cache (cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, expires_at REAL NOT NULL)")
    return connection

def _cache_key(namespace: str, value: str) -> str:
    return f"{namespace}:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"

def _cache_get(key: str) -> Any | None:
    connection = _db()
    try:
        row = connection.execute("SELECT payload, expires_at FROM cache WHERE cache_key=?", (key,)).fetchone()
        if not row:
            return None
        if row[1] <= time.time():
            connection.execute("DELETE FROM cache WHERE cache_key=?", (key,))
            connection.commit()
            return None
        return json.loads(row[0])
    finally:
        connection.close()

def _cache_set(key: str, payload: Any, ttl: int) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    connection = _db()
    try:
        connection.execute("INSERT INTO cache(cache_key,payload,expires_at) VALUES(?,?,?) ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload,expires_at=excluded.expires_at", (key, serialized, time.time()+ttl))
        connection.commit()
    finally:
        connection.close()

def _wait_for_provider(provider: str, interval: float) -> None:
    # Serializa chamadas neste processo para evitar rajadas ao serviço público.
    with _rate_lock:
        now = time.monotonic()
        delay = interval - (now - _last_request.get(provider, 0.0))
        if delay > 0:
            time.sleep(delay)
        _last_request[provider] = time.monotonic()

def approximate_coordinates(latitude: float, longitude: float) -> tuple[float, float]:
    """Arredonda a posição para duas casas antes de consultar terceiros."""
    return round(latitude, 2), round(longitude, 2)

def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi, dlambda = math.radians(lat2-lat1), math.radians(lon2-lon1)
    value = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlambda/2)**2
    return 2*radius*math.asin(math.sqrt(min(1.0, value)))

def _geocode(query: str) -> tuple[float, float]:
    normalized = " ".join(query.casefold().split())
    key = _cache_key("geocode", normalized)
    cached = _cache_get(key)
    if cached:
        return float(cached["lat"]), float(cached["lon"])
    _wait_for_provider("nominatim", NOMINATIM_INTERVAL)
    try:
        response = requests.get(NOMINATIM_URL, params={"q":query,"format":"jsonv2","limit":1,"countrycodes":"br"}, headers={**HEADERS,"Accept-Language":"pt-BR"}, timeout=(5,15))
    except requests.RequestException as exc:
        raise ProviderError("O serviço de busca de endereços está indisponível no momento. Tente mais tarde.") from exc
    if response.status_code in (403,429):
        raise ProviderError("O serviço de busca de endereços recusou ou limitou a consulta. Aguarde um pouco antes de tentar novamente.")
    if not response.ok:
        raise ProviderError("Não foi possível localizar essa região agora. Tente novamente mais tarde.")
    try:
        results = response.json()
        if not results:
            raise ProviderError("Não encontramos essa região. Tente informar bairro, cidade e estado.")
        lat, lon = approximate_coordinates(float(results[0]["lat"]), float(results[0]["lon"]))
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ProviderError("O serviço de endereços retornou uma resposta inválida.") from exc
    # A consulta original não é gravada; só se guarda a posição arredondada.
    _cache_set(key, {"lat":lat,"lon":lon}, GEOCODE_CACHE_SECONDS)
    return lat, lon

def _overpass_query(latitude: float, longitude: float) -> str:
    lat, lon, radius = f"{latitude:.2f}", f"{longitude:.2f}", SEARCH_RADIUS_METERS
    return f'''[out:json][timeout:25];
(
 nwr["amenity"="food_bank"](around:{radius},{lat},{lon});
 nwr["social_facility"~"^(food_bank|community_centre|charity|shelter)$"](around:{radius},{lat},{lon});
 nwr["office"~"^(ngo|charity)$"](around:{radius},{lat},{lon});
 nwr["amenity"="place_of_worship"](around:{radius},{lat},{lon});
 nwr["amenity"="social_facility"](around:{radius},{lat},{lon});
 nwr["amenity"="community_centre"](around:{radius},{lat},{lon});
 nwr["community_centre"](around:{radius},{lat},{lon});
);
out center tags;'''

def _category(tags: dict[str, str]) -> str:
    if tags.get("amenity") == "food_bank" or tags.get("social_facility") == "food_bank":
        return "Banco de alimentos / ponto de arrecadação"
    if tags.get("office") in {"ngo","charity"} or tags.get("social_facility") == "charity":
        return "ONG / instituição beneficente"
    if tags.get("amenity") == "place_of_worship":
        return "Instituição religiosa"
    if tags.get("social_facility") == "community_centre" or "community_centre" in tags:
        return "Centro comunitário"
    return "Assistência social / instituição comunitária"

def _address(tags: dict[str, str]) -> str:
    if tags.get("addr:full"):
        return tags["addr:full"]
    parts = [tags.get("addr:street"),tags.get("addr:housenumber"),tags.get("addr:suburb"),tags.get("addr:city")]
    return ", ".join(part for part in parts if part) or "Endereço não informado no cadastro"

def _fetch_places(latitude: float, longitude: float) -> list[dict[str, Any]]:
    global _overpass_cooldown_until
    latitude, longitude = approximate_coordinates(latitude, longitude)
    cache_value = f"{latitude:.2f},{longitude:.2f},{SEARCH_RADIUS_METERS}"
    cache_key = _cache_key("places", cache_value)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    now = time.monotonic()
    if now < _overpass_cooldown_until:
        remaining = max(1, math.ceil(_overpass_cooldown_until-now))
        raise ProviderError(f"A consulta está temporariamente pausada. Aguarde cerca de {remaining} segundos.")
    _wait_for_provider("overpass", OVERPASS_INTERVAL)
    try:
        response = requests.post(OVERPASS_URL, data={"data":_overpass_query(latitude,longitude)}, headers=HEADERS, timeout=(8,35))
    except requests.RequestException as exc:
        raise ProviderError("A fonte de instituições está indisponível. Nenhuma tentativa automática será repetida.") from exc
    if response.status_code in (429,406):
        _overpass_cooldown_until = time.monotonic()+OVERPASS_COOLDOWN_SECONDS
        raise ProviderError(f"A fonte de instituições limitou o acesso. Aguarde pelo menos {OVERPASS_COOLDOWN_SECONDS} segundos antes de tentar novamente.")
    if response.status_code == 403:
        raise ProviderError("A fonte pública recusou esta consulta. O sistema não repetirá a chamada automaticamente; tente mais tarde ou configure outro provedor.")
    if not response.ok:
        raise ProviderError("Não foi possível consultar os cadastros públicos agora. Tente mais tarde.")
    try:
        elements = response.json().get("elements", [])
    except (ValueError, AttributeError) as exc:
        raise ProviderError("A fonte de instituições retornou uma resposta inválida.") from exc
    places = {}
    for item in elements:
        tags = item.get("tags") or {}
        name = (tags.get("name") or tags.get("operator") or "").strip()
        if not name:
            continue
        center = item.get("center") or item
        try:
            place_lat, place_lon = float(center["lat"]), float(center["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        places[f'{item.get("type")}:{item.get("id")}'] = {
            "name":name,"address":_address(tags),"category":_category(tags),
            "distance_km":round(distance_km(latitude,longitude,place_lat,place_lon),1)
        }
    ordered = sorted(places.values(), key=lambda place:place["distance_km"])
    _cache_set(cache_key, ordered, PLACES_CACHE_SECONDS)
    return ordered

def search_by_text(query: str) -> dict[str, Any]:
    query = " ".join(query.strip().split())
    if len(query) < 3 or len(query) > 120:
        raise ValueError("Informe uma cidade, bairro ou CEP com até 120 caracteres.")
    lat, lon = _geocode(query)
    return {"results":_fetch_places(lat,lon),"approximate":True,"radius_km":round(SEARCH_RADIUS_METERS/1000,1),"source":"OpenStreetMap"}

def search_by_coordinates(latitude: float, longitude: float) -> dict[str, Any]:
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        raise ValueError("As coordenadas informadas são inválidas.")
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("As coordenadas estão fora dos limites permitidos.")
    # A coordenada exata não é persistida nem encaminhada ao provedor de pontos.
    lat, lon = approximate_coordinates(latitude,longitude)
    return {"results":_fetch_places(lat,lon),"approximate":True,"radius_km":round(SEARCH_RADIUS_METERS/1000,1),"source":"OpenStreetMap"}
