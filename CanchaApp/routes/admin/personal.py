"""Vistas administrativas: nómina (ficha del personal) y horarios de empleados (fase 1)."""

from datetime import date, timedelta

from flask import flash, jsonify, redirect, render_template, request, session, url_for

from CanchaApp.config import hoy_colombia
from CanchaApp.db.negocios import obtener_negocios_por_administrador
from CanchaApp.db.personal import (
    ESTADOS_HORARIO,
    METODOS_PAGO_NOMINA,
    TIPOS_CONTRATO,
    TIPOS_CUENTA,
    TIPOS_DOCUMENTO,
    alternar_activo_personal,
    alternar_turno_plantilla,
    crear_personal,
    crear_turno_plantilla,
    editar_personal,
    horarios_de_usuario,
    listar_horarios,
    listar_personal,
    listar_turnos_plantilla,
    pintar_celda,
    sincronizar_personal_dueno,
)
from CanchaApp.security import requiere_dueno, requiere_rol, url_retorno_segura

from .common import admin_bp

NOMBRES_DIA_CORTO = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
ACCIONES_BROCHA = ("turno", "borrar", "descanso", "programado", "cumplido", "falta")


def _negocio_filtrado(negocios):
    """negocio_id de la URL/formulario si es del dueño; si no, None (todos)."""
    valor = (request.values.get("negocio_id") or "").strip()
    if valor.isdigit() and any(n["id"] == int(valor) for n in negocios):
        return int(valor)
    return None


def _volver_nomina(negocio_id=None):
    return redirect(url_for("admin.ver_nomina", negocio_id=negocio_id) if negocio_id
                    else url_for("admin.ver_nomina"))


def _inicio_periodo():
    """Lunes de la semana pedida (semana=YYYY-Www o inicio=YYYY-MM-DD); por defecto, la actual."""
    semana = request.args.get("semana", "").strip()
    inicio = request.args.get("inicio", "").strip()
    if semana:
        try:
            anio, num = semana.split("-W")
            return date.fromisocalendar(int(anio), int(num), 1)
        except ValueError:
            pass
    if inicio:
        try:
            return date.fromisoformat(inicio)
        except ValueError:
            pass
    hoy = hoy_colombia()
    return hoy - timedelta(days=hoy.weekday())


# ---------------- NÓMINA (solo dueño) ----------------

@admin_bp.route("/administrador/nomina")
@requiere_dueno(destino_error="inicio.inicio")
def ver_nomina():
    admin_id = session["usuario_id"]
    sincronizar_personal_dueno(admin_id)
    negocios = obtener_negocios_por_administrador(admin_id)
    negocio_id = _negocio_filtrado(negocios)
    usuario_abrir = request.args.get("usuario_id", "").strip()
    personal = listar_personal(admin_id, negocio_id)
    abrir_personal_id = None
    if usuario_abrir.isdigit():
        abrir_personal_id = next((p["id"] for p in personal if p["usuario_id"] == int(usuario_abrir)), None)
    return render_template(
        "admin_nomina.html",
        negocios=negocios,
        negocio_id_sel=negocio_id,
        personal=personal,
        turnos=listar_turnos_plantilla(admin_id, negocio_id),
        abrir_personal_id=abrir_personal_id,
        tipos_documento=TIPOS_DOCUMENTO,
        tipos_contrato=TIPOS_CONTRATO,
        tipos_cuenta=TIPOS_CUENTA,
        metodos_pago=METODOS_PAGO_NOMINA,
    )


@admin_bp.route("/administrador/nomina/personal/crear", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def crear_personal_nomina():
    negocio_id = request.form.get("negocio_id", "").strip()
    _id, error = crear_personal(session["usuario_id"], negocio_id, request.form)
    flash(error or "Persona agregada a la nómina (sin acceso al sistema).", "error" if error else "exito")
    return _volver_nomina(negocio_id if negocio_id.isdigit() else None)


@admin_bp.route("/administrador/nomina/personal/<int:personal_id>/editar", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def editar_personal_nomina(personal_id):
    ok, msg = editar_personal(personal_id, session["usuario_id"], request.form)
    flash(msg, "exito" if ok else "error")
    return redirect(url_retorno_segura(url_for("admin.ver_nomina")))


@admin_bp.route("/administrador/nomina/personal/<int:personal_id>/toggle", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def alternar_personal_nomina(personal_id):
    ok, _estado, msg = alternar_activo_personal(personal_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_retorno_segura(url_for("admin.ver_nomina")))


@admin_bp.route("/administrador/nomina/turnos-plantilla/crear", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def crear_turno_plantilla_nomina():
    f = request.form
    _id, error = crear_turno_plantilla(
        session["usuario_id"], f.get("negocio_id", ""), f.get("nombre", ""), f.get("hora_inicio", ""),
        f.get("hora_fin", ""), es_descanso=f.get("es_descanso") in ("1", "on"), valor_turno=f.get("valor_turno"),
    )
    flash(error or "Turno guardado.", "error" if error else "exito")
    return redirect(url_retorno_segura(url_for("admin.ver_nomina")))


@admin_bp.route("/administrador/nomina/turnos-plantilla/<int:turno_id>/toggle", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def alternar_turno_plantilla_nomina(turno_id):
    ok, msg = alternar_turno_plantilla(turno_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_retorno_segura(url_for("admin.ver_nomina")))


# ---------------- HORARIOS (solo dueño) ----------------

@admin_bp.route("/administrador/horarios")
@requiere_dueno(destino_error="inicio.inicio")
def ver_horarios():
    admin_id = session["usuario_id"]
    sincronizar_personal_dueno(admin_id)
    negocios = obtener_negocios_por_administrador(admin_id)
    negocio_id = _negocio_filtrado(negocios) or (negocios[0]["id"] if negocios else None)
    inicio = _inicio_periodo()
    num_dias = 14 if request.args.get("dias") == "14" else 7
    dias = [inicio + timedelta(days=i) for i in range(num_dias)]
    hasta = dias[-1]

    personal = listar_personal(admin_id, negocio_id, solo_activos=True) if negocio_id else []
    horarios = listar_horarios(admin_id, inicio.isoformat(), hasta.isoformat(), negocio_id) if negocio_id else []
    por_celda = {}
    for h in horarios:
        por_celda.setdefault((h["personal_id"], h["fecha"]), []).append(h)
    filas = [
        {
            "id": p["id"],
            "nombre": p["nombre"],
            "cargo": p["cargo"],
            "celdas": [{"fecha": d.isoformat(), "turnos": por_celda.get((p["id"], d.isoformat()), [])}
                       for d in dias],
        }
        for p in personal
    ]
    iso = inicio.isocalendar()
    return render_template(
        "admin_horarios.html",
        negocios=negocios,
        negocio_id_sel=negocio_id,
        dias=[{"fecha": d.isoformat(), "nombre": NOMBRES_DIA_CORTO[d.weekday()], "num": d.day,
               "es_hoy": d == hoy_colombia()} for d in dias],
        filas=filas,
        turnos=listar_turnos_plantilla(admin_id, negocio_id, solo_activos=True) if negocio_id else [],
        semana_actual=f"{iso[0]}-W{iso[1]:02d}",
        inicio=inicio.isoformat(),
        anterior=(inicio - timedelta(days=num_dias)).isoformat(),
        siguiente=(inicio + timedelta(days=num_dias)).isoformat(),
        num_dias=num_dias,
        estados=ESTADOS_HORARIO,
    )


@admin_bp.route("/administrador/horarios/asignar", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def asignar_horario_admin():
    """Modo brocha: asigna/borra/marca una celda (persona × día). Acepta JSON (fetch) o formulario."""
    es_json = request.is_json
    datos = (request.get_json(silent=True) or {}) if es_json else request.form
    admin_id = session["usuario_id"]

    def numero(clave):
        valor = str(datos.get(clave, "") or "").strip()
        return int(valor) if valor.isdigit() else None

    personal_id, negocio_id, turno_id = numero("personal_id"), numero("negocio_id"), numero("turno_id")
    fecha = str(datos.get("fecha", "") or "").strip()
    accion = str(datos.get("accion", "") or "").strip()
    if not personal_id or not negocio_id or accion not in ACCIONES_BROCHA or (accion == "turno" and not turno_id):
        ok, msg = False, "Datos incompletos para la celda."
    else:
        ok, msg = pintar_celda(admin_id, personal_id, fecha, negocio_id, accion, turno_id)

    if es_json:
        celda = []
        if ok:
            celda = [
                {"turno_nombre": h["turno_nombre"] or "", "hora_inicio": h["hora_inicio"],
                 "hora_fin": h["hora_fin"], "horas": h["horas"], "estado": h["estado"]}
                for h in listar_horarios(admin_id, fecha, fecha, negocio_id) if h["personal_id"] == personal_id
            ]
        return jsonify({"ok": ok, "mensaje": msg, "celda": celda}), (200 if ok else 400)
    flash(msg, "exito" if ok else "error")
    return redirect(url_retorno_segura(url_for("admin.ver_horarios", negocio_id=negocio_id)))


# ---------------- MI HORARIO (empleado activo) ----------------

@admin_bp.route("/administrador/mi-horario")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def ver_mi_horario():
    """Solo lectura: los turnos propios del usuario en sesión. Nunca datos de pago ni de otros."""
    inicio = _inicio_periodo()
    hasta = inicio + timedelta(days=13)
    turnos = horarios_de_usuario(session["usuario_id"], inicio.isoformat(), hasta.isoformat())
    por_fecha = {}
    for t in turnos:
        por_fecha.setdefault(t["fecha"], []).append(t)
    dias = []
    for i in range(14):
        d = inicio + timedelta(days=i)
        dias.append({
            "fecha": d.isoformat(),
            "nombre": NOMBRES_DIA_CORTO[d.weekday()],
            "num": d.day,
            "es_hoy": d == hoy_colombia(),
            "turnos": por_fecha.get(d.isoformat(), []),
        })
    total_horas = sum(float(t["horas"] or 0) for t in turnos if t["estado"] != "descanso")
    return render_template(
        "admin_mi_horario.html",
        dias=dias,
        total_horas=round(total_horas, 2),
        anterior=(inicio - timedelta(days=14)).isoformat(),
        siguiente=(inicio + timedelta(days=14)).isoformat(),
    )
