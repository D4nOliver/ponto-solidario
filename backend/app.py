"""Aplicação Flask do Ponto Solidário."""
import math
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from backend.search_service import ProviderError, search_by_coordinates, search_by_text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
app = Flask(__name__, static_folder=str(PROJECT_ROOT/"assets"), static_url_path="/assets")
app.config["MAX_CONTENT_LENGTH"] = 4*1024

@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(self)"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = ("default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; font-src 'self'")
    return response

@app.get("/")
def index():
    return send_from_directory(PROJECT_ROOT,"index.html")

@app.get("/api/health")
def health():
    return jsonify({"status":"ok","service":"Ponto Solidário"})

@app.post("/api/search")
def search():
    if not request.is_json:
        return jsonify({"error":"Envie a pesquisa no formato JSON."}),415
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict):
        return jsonify({"error":"Os dados da pesquisa são inválidos."}),400
    try:
        if "query" in payload:
            query=payload.get("query")
            if not isinstance(query,str): raise ValueError("Informe uma cidade, bairro ou CEP.")
            result=search_by_text(query)
        elif "latitude" in payload and "longitude" in payload:
            lat,lon=payload.get("latitude"),payload.get("longitude")
            if isinstance(lat,bool) or isinstance(lon,bool) or not isinstance(lat,(int,float)) or not isinstance(lon,(int,float)):
                raise ValueError("As coordenadas informadas são inválidas.")
            if not (math.isfinite(lat) and math.isfinite(lon)): raise ValueError("As coordenadas informadas são inválidas.")
            result=search_by_coordinates(float(lat),float(lon))
        else:
            raise ValueError("Informe uma região ou autorize a localização atual.")
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"error":str(exc)}),400
    except ProviderError as exc:
        return jsonify({"error":str(exc)}),503

@app.errorhandler(413)
def too_large(_error):
    return jsonify({"error":"A solicitação enviada é muito grande."}),413
