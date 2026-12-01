"""Inicialização local: python run.py"""
import logging
from backend.app import app
if __name__ == "__main__":
    # Evita registrar IPs e caminhos de requisição no log de desenvolvimento.
    logging.getLogger("werkzeug").disabled = True
    app.run(host="127.0.0.1",port=5000,debug=False)
