"""Vistas administrativas: cierre de caja diario."""

from datetime import date

from flask import flash, redirect, render_template, request, session, url_for

from CanchaApp.config import hoy_colombia
from CanchaApp.config import METODOS_PAGO
from CanchaApp.db.caja import obtener_cierre_caja
from CanchaApp.db.canchas import resolver_abono_cancelado
from CanchaApp.db.gastos import eliminar_gasto, obtener_gastos, registrar_gasto
from CanchaApp.db.negocios import obtener_negocios_por_administrador
from CanchaApp.db.reportes import enlace_whatsapp, texto_whatsapp_caja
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
    registrado_por = session["usuario_id"] if es_empleado else None
    caja = obtener_cierre_caja(
        admin_id,
        fecha.isoformat(),
        negocio_id=negocio_id,
        registrado_por=registrado_por,
    )
    gastos = obtener_gastos(admin_id, fecha.isoformat(), fecha.isoformat(), negocio_id, registrado_por)
    total_gastos = sum(g["monto"] for g in gastos)
    alcance = next((n["nombre"] for n in negocios if n["id"] == negocio_id), "Todos mis negocios")
    if es_empleado:
        alcance = f"Turno de {session.get('usuario_nombre') or 'empleado'}"
    elif len(negocios) == 1:
        alcance = negocios[0]["nombre"]
    texto = texto_whatsapp_caja(caja, fecha.isoformat(), alcance, gastos)
    return render_template(
        "admin_caja.html",
        caja=caja,
        gastos=gastos,
        total_gastos=total_gastos,
        caja_neta=caja["total_recibido"] - caja["devoluciones"] - total_gastos,
        metodos_pago=METODOS_PAGO,
        whatsapp_texto=texto,
        whatsapp_url=enlace_whatsapp(texto),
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


@admin_bp.route("/administrador/gastos", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def registrar_gasto_admin():
    """Registra un gasto del día. El empleado solo puede anotarlo hoy y en su negocio."""
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    hoy = hoy_colombia()
    if es_empleado:
        fecha, negocio_id = hoy, negocio_empleado_id
    else:
        try:
            fecha = date.fromisoformat(request.form.get("fecha", "").strip() or hoy.isoformat())
        except ValueError:
            fecha = hoy
        negocio_raw = request.form.get("negocio_id", "").strip()
        negocio_id = int(negocio_raw) if negocio_raw.isdigit() else None
    ok, msg = registrar_gasto(
        admin_id,
        fecha.isoformat(),
        request.form.get("concepto", ""),
        request.form.get("monto", ""),
        request.form.get("metodo_pago", "Efectivo"),
        negocio_id=negocio_id,
        registrado_por=session["usuario_id"],
    )
    flash(msg, "exito" if ok else "error")
    if es_empleado:
        return redirect(url_for("admin.ver_cierre_caja"))
    return redirect(url_for("admin.ver_cierre_caja", fecha=fecha.isoformat(), negocio_id=negocio_id or None))


@admin_bp.route("/administrador/gastos/<int:gasto_id>/eliminar", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def eliminar_gasto_admin(gasto_id):
    ok = eliminar_gasto(gasto_id, session["usuario_id"])
    flash("Gasto eliminado." if ok else "No se encontró ese gasto.", "exito" if ok else "error")
    return redirect(url_for(
        "admin.ver_cierre_caja",
        fecha=request.form.get("fecha") or None,
        negocio_id=request.form.get("negocio_id") or None,
    ))
