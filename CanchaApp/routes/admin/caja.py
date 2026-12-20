"""Vistas administrativas: cierre de caja diario."""

from datetime import date

from flask import flash, redirect, render_template, request, session, url_for

from CanchaApp.config import hoy_colombia
from CanchaApp.db.caja import obtener_cierre_caja
from CanchaApp.db.canchas import resolver_abono_cancelado
from CanchaApp.db.negocios import obtener_negocios_por_administrador
from CanchaApp.security import requiere_dueno, requiere_rol

from .common import _contexto_operador, admin_bp


@admin_bp.route("/administrador/caja")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def ver_cierre_caja():
    """Cierre de caja diario. El empleado solo ve la caja de hoy registrada por él (su turno)."""
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    hoy = hoy_colombia()
    fecha = hoy
    if not es_empleado:
        try:
            fecha = date.fromisoformat(request.args.get("fecha", "").strip() or hoy.isoformat())
        except ValueError:
            fecha = hoy
    negocio_id = negocio_empleado_id
    negocios = []
    if not es_empleado:
        negocios = obtener_negocios_por_administrador(admin_id)
        param = request.args.get("negocio_id", "").strip()
        if param.isdigit() and any(n["id"] == int(param) for n in negocios):
            negocio_id = int(param)
    caja = obtener_cierre_caja(
        admin_id,
        fecha.isoformat(),
        negocio_id=negocio_id,
        registrado_por=session["usuario_id"] if es_empleado else None,
    )
    return render_template(
        "admin_caja.html",
        caja=caja,
        es_empleado=es_empleado,
        negocios=negocios,
        negocio_id_sel=negocio_id,
        fecha_sel=fecha.isoformat(),
        es_hoy=fecha == hoy,
    )


@admin_bp.route("/administrador/caja/abono/<int:reserva_id>", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def resolver_abono_admin(reserva_id):
    """El dueño decide si retiene o devuelve el abono de una reserva cancelada por el jugador."""
    destino = request.form.get("destino_abono", "").strip()
    ok, msg = resolver_abono_cancelado(reserva_id, session["usuario_id"], destino)
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.ver_cierre_caja", fecha=request.form.get("fecha") or None))
