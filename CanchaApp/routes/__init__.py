"""Registro de blueprints organizados por pantalla de Ready Match."""

from CanchaApp.routes.admin import admin_bp
from CanchaApp.routes.auth import auth_bp
from CanchaApp.routes.canchas import canchas_bp
from CanchaApp.routes.inicio import inicio_bp
from CanchaApp.routes.negocios import negocios_bp
from CanchaApp.routes.partidos import partidos_bp
from CanchaApp.routes.perfil import perfil_bp
from CanchaApp.routes.pwa import pwa_bp
from CanchaApp.routes.reservas import reservas_bp


def registrar_rutas(app):
    """Conecta todos los módulos de rutas a la aplicación Flask."""
    app.register_blueprint(inicio_bp)
    app.register_blueprint(canchas_bp)
    app.register_blueprint(negocios_bp)
    app.register_blueprint(partidos_bp)
    app.register_blueprint(reservas_bp)
    app.register_blueprint(perfil_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(pwa_bp)
