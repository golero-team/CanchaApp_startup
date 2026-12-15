"""Ejecutar con python app.py; WSGI: app:app."""

import os

from CanchaApp import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")
