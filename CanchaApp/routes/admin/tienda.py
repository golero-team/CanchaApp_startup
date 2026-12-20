"""Tienda / cantina interna: venta rápida, cuentas de cancha, productos, inventario y auditoría.

Dueño y empleado activo operan la tienda. El empleado queda amarrado a su negocio;
la auditoría de utilidad (margen, anulaciones, cambios de precio) es solo del dueño.
"""

from datetime import date

from flask import flash, jsonify, redirect, render_template, request, session, url_for

from CanchaApp.config import METODOS_PAGO, hoy_colombia
from CanchaApp.db.negocios import obtener_negocios_por_administrador
from CanchaApp.db.tienda import (
    CATEGORIAS,
    TiendaError,
    anular_venta,
    cambiar_estado_producto,
    cobrar_venta,
    crear_producto,
    editar_producto,
    guardar_o_cobrar_venta,
    historial_anulaciones,
    historial_precios,
    listar_productos,
    listar_ventas,
    registrar_movimiento_inventario,
    reserva_para_cuenta,
    reservas_para_cuenta,
    resumen_utilidad,
)
from CanchaApp.security import requiere_dueno, requiere_rol

from .common import _contexto_operador, admin_bp

PESTANAS = ("vender", "cuentas", "productos", "historial")


def _datos_peticion():
    if request.is_json:
        datos = request.get_json(silent=True)
        return datos if isinstance(datos, dict) else {}
    return request.form.to_dict()


def _negocio_elegido(valor, negocio_empleado_id, negocios):
    """Negocio sobre el que se opera: el del empleado, el elegido por el dueño o su único negocio."""
    if negocio_empleado_id:
        return negocio_empleado_id
    texto = str(valor or "").strip()
    if texto:
        # Un negocio indicado que no es del dueño nunca cae en silencio a otro.
        return int(texto) if texto.isdigit() and any(n["id"] == int(texto) for n in negocios) else None
    if len(negocios) == 1:
        return negocios[0]["id"]
    return None


def _volver(tab="vender", negocio_id=None, es_empleado=False):
    destino = request.form.get("tab") or tab
    if destino not in PESTANAS:
        destino = "vender"
    return redirect(url_for("admin.ver_tienda", tab=destino, negocio_id=None if es_empleado else negocio_id))


def _responder_error(mensaje, tab="vender", negocio_id=None, es_empleado=False):
    if request.is_json:
        return jsonify({"ok": False, "error": mensaje}), 400
    flash(mensaje, "error")
    return _volver(tab, negocio_id, es_empleado)


@admin_bp.route("/administrador/tienda")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def ver_tienda():
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    negocios = [] if es_empleado else obtener_negocios_por_administrador(admin_id)
    hoy = hoy_colombia().isoformat()

    reserva_sel = None
    reserva_param = request.args.get("reserva_id", "").strip()
    if reserva_param.isdigit():
        reserva_sel = reserva_para_cuenta(admin_id, int(reserva_param), negocio_empleado_id)
        if reserva_sel is None:
            flash("Esa reserva no está activa o no es de tu negocio.", "error")

    negocio_id = _negocio_elegido(
        reserva_sel["negocio_id"] if reserva_sel else request.args.get("negocio_id"), negocio_empleado_id, negocios
    )
    if not negocio_id and negocios:
        negocio_id = negocios[0]["id"]
    tab = request.args.get("tab", "vender")
    if tab not in PESTANAS:
        tab = "vender"

    productos = listar_productos(admin_id, negocio_id) if negocio_id else []
    reservas = reservas_para_cuenta(admin_id, negocio_id, hoy) if negocio_id else []
    if reserva_sel and not any(r["id"] == reserva_sel["id"] for r in reservas):
        reservas.insert(0, reserva_sel)
    abiertas = listar_ventas(admin_id, negocio_id, estado="abierta", limite=100) if negocio_id else []
    historial = listar_ventas(admin_id, negocio_id, fecha=hoy, limite=100) if negocio_id else []
    return render_template(
        "admin_tienda.html",
        tab=tab,
        es_empleado=es_empleado,
        negocios=negocios,
        negocio_id_sel=negocio_id,
        productos=productos,
        categorias=CATEGORIAS,
        metodos_pago=METODOS_PAGO,
        reservas=reservas,
        reserva_sel=reserva_sel,
        abiertas=abiertas,
        historial=historial,
        hoy=hoy,
    )


@admin_bp.route("/administrador/tienda/venta/guardar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def guardar_venta_tienda():
    """Un solo POST: venta de mostrador (pagada o mixta) o abrir/sumar/cobrar una cuenta de cancha."""
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    datos = _datos_peticion()
    negocios = [] if es_empleado else obtener_negocios_por_administrador(admin_id)
    venta_id = datos.get("venta_id")
    reserva_id = datos.get("reserva_id")
    negocio_id = _negocio_elegido(datos.get("negocio_id"), negocio_empleado_id, negocios)
    try:
        resultado = guardar_o_cobrar_venta(
            admin_id,
            session["usuario_id"],
            items=datos.get("items") or [],
            # Para ventas o reservas ya existentes el dueño no queda limitado a un negocio.
            negocio_id=negocio_empleado_id if (venta_id or reserva_id) else negocio_id,
            venta_id=int(venta_id) if str(venta_id or "").isdigit() else None,
            reserva_id=int(reserva_id) if str(reserva_id or "").isdigit() else None,
            etiqueta=datos.get("etiqueta"),
            pagos=datos.get("pagos") or [],
        )
    except TiendaError as exc:
        return _responder_error(str(exc), negocio_id=negocio_id, es_empleado=es_empleado)
    venta = resultado["venta"]
    mensaje = "Venta cobrada." if venta["estado"] == "pagada" else "Cuenta guardada."
    if request.is_json:
        return jsonify({"ok": True, "mensaje": mensaje, **resultado})
    flash(mensaje, "exito")
    return _volver("vender", venta["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/venta/<int:venta_id>/cobrar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cobrar_venta_tienda(venta_id):
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    datos = _datos_peticion()
    pagos = datos.get("pagos")
    if pagos is None:  # formulario simple: un método y un monto
        pagos = [{"metodo_pago": datos.get("metodo_pago", ""), "monto": datos.get("monto", "")}]
    try:
        resultado = cobrar_venta(admin_id, session["usuario_id"], venta_id, pagos, negocio_empleado_id)
    except TiendaError as exc:
        return _responder_error(str(exc), tab="cuentas", es_empleado=es_empleado)
    venta = resultado["venta"]
    mensaje = "Cuenta cobrada." if venta["estado"] == "pagada" else "Abono registrado en la cuenta."
    if request.is_json:
        return jsonify({"ok": True, "mensaje": mensaje, **resultado})
    flash(mensaje, "exito")
    return _volver("cuentas", venta["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/venta/<int:venta_id>/anular", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def anular_venta_tienda(venta_id):
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    datos = _datos_peticion()
    try:
        venta = anular_venta(
            admin_id, session["usuario_id"], venta_id, datos.get("motivo_anulacion"), negocio_empleado_id
        )
    except TiendaError as exc:
        return _responder_error(str(exc), tab="historial", es_empleado=es_empleado)
    if request.is_json:
        return jsonify({"ok": True, "mensaje": "Venta anulada.", "venta": venta})
    flash("Venta anulada: se devolvió el dinero y el stock.", "exito")
    return _volver("historial", venta["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/producto/crear", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def crear_producto_tienda():
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    datos = _datos_peticion()
    negocios = [] if es_empleado else obtener_negocios_por_administrador(admin_id)
    negocio_id = _negocio_elegido(datos.get("negocio_id"), negocio_empleado_id, negocios)
    try:
        producto = crear_producto(admin_id, negocio_id, datos, session["usuario_id"])
    except TiendaError as exc:
        return _responder_error(str(exc), tab="productos", negocio_id=negocio_id, es_empleado=es_empleado)
    if request.is_json:
        return jsonify({"ok": True, "producto": producto})
    flash(f"Producto «{producto['nombre']}» creado.", "exito")
    return _volver("productos", producto["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/producto/<int:producto_id>/editar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def editar_producto_tienda(producto_id):
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    try:
        producto = editar_producto(admin_id, producto_id, _datos_peticion(), session["usuario_id"],
                                   negocio_empleado_id)
    except TiendaError as exc:
        return _responder_error(str(exc), tab="productos", es_empleado=es_empleado)
    if request.is_json:
        return jsonify({"ok": True, "producto": producto})
    flash("Producto actualizado.", "exito")
    return _volver("productos", producto["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/producto/<int:producto_id>/toggle", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cambiar_estado_producto_tienda(producto_id):
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    try:
        producto = cambiar_estado_producto(admin_id, producto_id, negocio_empleado_id)
    except TiendaError as exc:
        return _responder_error(str(exc), tab="productos", es_empleado=es_empleado)
    if request.is_json:
        return jsonify({"ok": True, "producto": producto})
    flash("Producto activado." if producto["activo"] else "Producto desactivado.", "exito")
    return _volver("productos", producto["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/inventario/movimiento", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def movimiento_inventario_tienda():
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    datos = _datos_peticion()
    try:
        producto = registrar_movimiento_inventario(
            admin_id,
            datos.get("producto_id") if str(datos.get("producto_id") or "").isdigit() else 0,
            (datos.get("tipo") or "").strip(),
            datos.get("cantidad"),
            session["usuario_id"],
            negocio_id=negocio_empleado_id,
            costo_unitario=datos.get("costo_unitario"),
            nota=datos.get("nota", ""),
        )
    except TiendaError as exc:
        return _responder_error(str(exc), tab="productos", es_empleado=es_empleado)
    if request.is_json:
        return jsonify({"ok": True, "producto": producto})
    flash(f"Inventario actualizado: «{producto['nombre']}» queda con {producto['stock_actual']}.", "exito")
    return _volver("productos", producto["negocio_id"], es_empleado)


@admin_bp.route("/administrador/tienda/auditoria")
@requiere_dueno(destino_error="admin.ver_tienda", mensaje="La auditoría de la tienda es solo para el dueño.")
def ver_auditoria_tienda():
    admin_id = session["usuario_id"]
    negocios = obtener_negocios_por_administrador(admin_id)
    hoy = hoy_colombia()
    try:
        desde = date.fromisoformat(request.args.get("desde", "").strip() or hoy.replace(day=1).isoformat())
        hasta = date.fromisoformat(request.args.get("hasta", "").strip() or hoy.isoformat())
    except ValueError:
        desde, hasta = hoy.replace(day=1), hoy
    if desde > hasta:
        desde, hasta = hasta, desde
    param = request.args.get("negocio_id", "").strip()
    negocio_id = int(param) if param.isdigit() and any(n["id"] == int(param) for n in negocios) else None
    return render_template(
        "admin_tienda_auditoria.html",
        negocios=negocios,
        negocio_id_sel=negocio_id,
        desde=desde.isoformat(),
        hasta=hasta.isoformat(),
        utilidad=resumen_utilidad(admin_id, desde.isoformat(), hasta.isoformat(), negocio_id),
        anulaciones=historial_anulaciones(admin_id, desde.isoformat(), hasta.isoformat(), negocio_id),
        cambios=historial_precios(admin_id, desde.isoformat(), hasta.isoformat(), negocio_id),
    )
