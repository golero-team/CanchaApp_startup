"""Blueprint de la pantalla de Inicio (limpia: saludo, deportes, destacadas y ver todas)."""

from flask import Blueprint, render_template, session, url_for

from CanchaApp.config import DEPORTES_CATALOGO, hoy_colombia
from CanchaApp.db.canchas import obtener_todas_las_canchas
from CanchaApp.db.negocios import obtener_negocios_con_ubicacion, obtener_negocios_destacados
from CanchaApp.db.usuarios import obtener_ids_favoritos
from CanchaApp.services.catalogo import enriquecer_canchas

inicio_bp = Blueprint("inicio", __name__)


@inicio_bp.route("/")
def inicio():
    fecha_hoy = hoy_colombia().isoformat()
    favoritos_ids = obtener_ids_favoritos(session.get("usuario_id"))
    canchas_bd = obtener_todas_las_canchas()[:5]
    canchas_destacadas = enriquecer_canchas(canchas_bd, fecha_hoy, favoritos_ids)

    negocios_mapa = obtener_negocios_con_ubicacion()
    negocios_mapa_json = [_negocio_mapa_json(n) for n in negocios_mapa]

    return render_template(
        "index.html",
        deportes=DEPORTES_CATALOGO,
        canchas=canchas_destacadas,
        negocios_mapa=negocios_mapa,
        negocios_mapa_json=negocios_mapa_json,
        negocios_destacados=obtener_negocios_destacados(30),
    )


def _negocio_mapa_json(n):
    """JSON limpio para el mapa: id, nombre, latitud, longitud, ciudad, foto_perfil, precio_minimo."""
    foto = (n.get("logo") or n.get("portada") or "").strip()
    return {
        "id": n.get("id"),
        "nombre": n.get("nombre") or "",
        "latitud": n.get("latitud"),
        "longitud": n.get("longitud"),
        "ciudad": (n.get("ciudad") or "").strip(),
        "direccion": (n.get("direccion") or "").strip(),
        "foto_perfil": foto,
        "logo": foto,
        "precio_minimo": n.get("precio_minimo"),
        "deportes": n.get("deportes") or [],
        "etiqueta": (n.get("direccion") or "").strip(),
        "url": url_for("negocios.ver_negocio", negocio_id=n.get("id")),
    }


@inicio_bp.route("/privacidad")
def privacidad():
    return render_template("legal.html", pagina="privacidad")


@inicio_bp.route("/terminos")
def terminos():
    return render_template("legal.html", pagina="terminos")
