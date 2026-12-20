"""Nómina (fase 1): ficha del personal, plantillas de turno y horarios de empleados.

Todas las consultas filtran por administrador_id (y negocio_id cuando aplica) para
que un dueño nunca vea ni toque el personal de otro. El correo de la ficha es el de
nómina/comprobantes y NUNCA modifica usuarios.correo (login, UNIQUE). El estado
activo sí se sincroniza con usuarios cuando la ficha tiene login (usuario_id).
"""

import re
from datetime import date, timedelta

from CanchaApp.config import ahora_colombia, normalizar_celular_colombiano
from CanchaApp.db.connection import obtener_conexion

TIPOS_DOCUMENTO = ["CC", "CE", "TI", "PPT", "Pasaporte", "NIT"]
TIPOS_CONTRATO = {
    "fijo": "Fijo (mensual)",
    "por_turno": "Por turno",
    "por_hora": "Por hora",
    "temporal": "Temporal",
}
TIPOS_CUENTA = ["Ahorros", "Corriente", "Billetera"]
METODOS_PAGO_NOMINA = ["Efectivo", "Transferencia", "Nequi", "Daviplata"]
ESTADOS_HORARIO = ["programado", "cumplido", "falta", "descanso", "reemplazo"]
MAX_VALOR_BASE = 100_000_000
CORREO_INTERNO_SUFIJO = "@empleado.golero.invalid"

_RE_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_RE_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------------- utilidades ----------------

def _ahora_iso():
    return ahora_colombia().isoformat(timespec="seconds")


def _correo_visible(correo):
    """El correo de relleno de empleados sin correo (PR cédula) no se copia a la ficha."""
    correo = (correo or "").strip().lower()
    return "" if correo.endswith(CORREO_INTERNO_SUFIJO) else correo


def _negocio_del_dueno(conexion, negocio_id, administrador_id):
    try:
        negocio_id = int(negocio_id)
    except (TypeError, ValueError):
        return None
    return conexion.execute(
        "SELECT id, nombre FROM negocios WHERE id = ? AND administrador_id = ?",
        (negocio_id, administrador_id),
    ).fetchone()


def hora_a_minutos(hora):
    if not hora or not _RE_HORA.match(hora):
        return None
    return int(hora[:2]) * 60 + int(hora[3:])


def calcular_horas(hora_inicio, hora_fin):
    """Horas entre dos HH:MM. Si fin <= inicio el turno cruza la medianoche (22:00-06:00 = 8)."""
    ini, fin = hora_a_minutos(hora_inicio), hora_a_minutos(hora_fin)
    if ini is None or fin is None or ini == fin:
        return None
    minutos = fin - ini if fin > ini else fin + 1440 - ini
    return round(minutos / 60, 2)


def _intervalo(fecha_iso, hora_inicio, hora_fin):
    """(inicio, fin) en minutos absolutos desde una época, para comparar cruces entre días."""
    ini = hora_a_minutos(hora_inicio)
    horas = calcular_horas(hora_inicio, hora_fin)
    if ini is None or horas is None:
        return None
    base = date.fromisoformat(fecha_iso).toordinal() * 1440 + ini
    return base, base + int(round(horas * 60))


def ficha_faltan_datos_pago(ficha):
    """True si a la ficha aún le falta tarifa o datos para pagarle."""
    if int(ficha["valor_base"] or 0) <= 0:
        return True
    metodo = (ficha["metodo_pago"] or "").strip()
    if not metodo:
        return True
    if metodo == "Efectivo":
        return False
    if metodo in ("Nequi", "Daviplata"):
        return not ((ficha["numero_cuenta"] or "").strip() or (ficha["whatsapp"] or "").strip())
    return not ((ficha["banco"] or "").strip() and (ficha["numero_cuenta"] or "").strip())


def _validar_ficha(datos):
    """Normaliza los campos editables. Devuelve (campos, error)."""
    def texto(clave, largo=120):
        return str(datos.get(clave, "") or "").strip()[:largo]

    campos = {"nombre": texto("nombre", 80)}
    if len(campos["nombre"]) < 2:
        return None, "Escribe el nombre de la persona."

    correo = texto("correo", 160).lower()
    if correo and not _RE_CORREO.match(correo):
        return None, "El correo de nómina no es válido. Corrígelo o déjalo vacío."
    campos["correo"] = correo

    telefono = texto("telefono", 20)
    campos["telefono"] = normalizar_celular_colombiano(telefono) or re.sub(r"[^\d+ ]", "", telefono)

    whatsapp = texto("whatsapp", 20)
    if whatsapp:
        whatsapp = normalizar_celular_colombiano(whatsapp)
        if not whatsapp:
            return None, "El WhatsApp debe ser un celular colombiano válido (10 dígitos, empieza por 3)."
    campos["whatsapp"] = whatsapp

    tipo_documento = texto("tipo_documento", 20) or "CC"
    if tipo_documento not in TIPOS_DOCUMENTO:
        return None, "Elige un tipo de documento válido."
    campos["tipo_documento"] = tipo_documento
    campos["documento"] = re.sub(r"[^0-9A-Za-z-]", "", texto("documento", 20))
    campos["cargo"] = texto("cargo", 60)

    tipo_contrato = texto("tipo_contrato", 20) or "por_turno"
    if tipo_contrato not in TIPOS_CONTRATO:
        return None, "Elige un tipo de contrato válido."
    campos["tipo_contrato"] = tipo_contrato

    valor_txt = texto("valor_base", 20).replace(".", "").replace(",", "").replace("$", "").strip() or "0"
    try:
        valor_base = int(valor_txt)
    except ValueError:
        return None, "El valor base debe ser un número."
    if valor_base < 0 or valor_base > MAX_VALOR_BASE:
        return None, "El valor base no es válido."
    campos["valor_base"] = valor_base

    metodo = texto("metodo_pago", 20)
    if metodo and metodo not in METODOS_PAGO_NOMINA:
        return None, "Elige un método de pago válido."
    campos["metodo_pago"] = metodo
    campos["banco"] = texto("banco", 60)
    tipo_cuenta = texto("tipo_cuenta", 20)
    if tipo_cuenta and tipo_cuenta not in TIPOS_CUENTA:
        return None, "Elige un tipo de cuenta válido."
    campos["tipo_cuenta"] = tipo_cuenta
    campos["numero_cuenta"] = re.sub(r"[^\d-]", "", texto("numero_cuenta", 30))
    seguridad = str(datos.get("aplica_seguridad_social", "") or "").strip().lower()
    campos["aplica_seguridad_social"] = 1 if seguridad in ("1", "on", "true", "si", "sí") else 0

    fecha_ingreso = texto("fecha_ingreso", 10)
    if fecha_ingreso:
        try:
            date.fromisoformat(fecha_ingreso)
        except ValueError:
            return None, "La fecha de ingreso no es válida."
    campos["fecha_ingreso"] = fecha_ingreso
    campos["notas"] = texto("notas", 500)
    return campos, None


# ---------------- sincronización con usuarios (empleados con login) ----------------

def _crear_ficha_desde_usuario(conexion, usuario, administrador_id):
    claves = usuario.keys()
    documento = (usuario["cedula"] or "") if "cedula" in claves else ""
    telefono = usuario["telefono"] or ""
    conexion.execute(
        """
        INSERT INTO personal_negocio
            (administrador_id, negocio_id, usuario_id, nombre, correo, telefono, whatsapp,
             documento, valor_base, activo, creado_en)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (administrador_id, usuario["negocio_id"], usuario["id"], usuario["nombre"] or "",
         _correo_visible(usuario["correo"]), telefono, normalizar_celular_colombiano(telefono),
         documento, 1 if (usuario["activo"] if usuario["activo"] is not None else 1) else 0, _ahora_iso()),
    )


def crear_ficha_para_empleado(usuario_id, administrador_id):
    """Crea la ficha de nómina de un empleado con login recién creado. Devuelve personal_id o None."""
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic()
        existente = conexion.execute(
            "SELECT id FROM personal_negocio WHERE usuario_id = ?", (usuario_id,)
        ).fetchone()
        if existente:
            conexion.commit()
            return existente["id"]
        usuario = conexion.execute(
            """
            SELECT usuarios.* FROM usuarios
            JOIN negocios ON negocios.id = usuarios.negocio_id
            WHERE usuarios.id = ? AND usuarios.tipo_usuario = 'empleado' AND negocios.administrador_id = ?
            """,
            (usuario_id, administrador_id),
        ).fetchone()
        if not usuario:
            conexion.rollback()
            return None
        _crear_ficha_desde_usuario(conexion, usuario, administrador_id)
        fila = conexion.execute("SELECT id FROM personal_negocio WHERE usuario_id = ?", (usuario_id,)).fetchone()
        conexion.commit()
        return fila["id"] if fila else None
    finally:
        conexion.close()


def sincronizar_personal_dueno(administrador_id):
    """Backfill idempotente: da ficha a los empleados del dueño que aún no la tienen."""
    conexion = obtener_conexion()
    try:
        faltantes = conexion.execute(
            """
            SELECT usuarios.* FROM usuarios
            JOIN negocios ON negocios.id = usuarios.negocio_id
            WHERE usuarios.tipo_usuario = 'empleado' AND negocios.administrador_id = ?
              AND NOT EXISTS (SELECT 1 FROM personal_negocio p WHERE p.usuario_id = usuarios.id)
            """,
            (administrador_id,),
        ).fetchall()
        if not faltantes:
            return 0
        conexion.commit()  # cierra la lectura antes de tomar el bloqueo de escritura
        conexion.begin_atomic()
        creadas = 0
        for usuario in faltantes:
            ya = conexion.execute(
                "SELECT 1 FROM personal_negocio WHERE usuario_id = ?", (usuario["id"],)
            ).fetchone()
            if not ya:
                _crear_ficha_desde_usuario(conexion, usuario, administrador_id)
                creadas += 1
        conexion.commit()
        return creadas
    finally:
        conexion.close()


def reflejar_activo_de_usuario(usuario_id, administrador_id, activo):
    """Equipo -> Nómina: copia el estado activo de la cuenta a su ficha."""
    conexion = obtener_conexion()
    try:
        conexion.execute(
            "UPDATE personal_negocio SET activo = ? WHERE usuario_id = ? AND administrador_id = ?",
            (1 if activo else 0, usuario_id, administrador_id),
        )
        conexion.commit()
    finally:
        conexion.close()


# ---------------- personal_negocio ----------------

_CAMPOS_FICHA = (
    "nombre", "correo", "telefono", "whatsapp", "tipo_documento", "documento", "cargo",
    "tipo_contrato", "valor_base", "metodo_pago", "banco", "tipo_cuenta", "numero_cuenta",
    "aplica_seguridad_social", "fecha_ingreso", "notas",
)


def listar_personal(administrador_id, negocio_id=None, solo_activos=False):
    where = ["p.administrador_id = ?"]
    params = [administrador_id]
    if negocio_id:
        where.append("p.negocio_id = ?")
        params.append(int(negocio_id))
    if solo_activos:
        where.append("p.activo = 1")
    conexion = obtener_conexion()
    filas = conexion.execute(
        f"""
        SELECT p.*, negocios.nombre AS negocio_nombre
        FROM personal_negocio p
        JOIN negocios ON negocios.id = p.negocio_id AND negocios.administrador_id = p.administrador_id
        WHERE {" AND ".join(where)}
        ORDER BY p.activo DESC, negocios.nombre ASC, p.nombre ASC
        """,
        params,
    ).fetchall()
    conexion.close()
    personal = []
    for fila in filas:
        item = dict(fila)
        item["faltan_datos_pago"] = ficha_faltan_datos_pago(fila)
        item["tiene_login"] = fila["usuario_id"] is not None
        item["wa_numero"] = f"57{fila['whatsapp']}" if fila["whatsapp"] else ""
        personal.append(item)
    return personal


def obtener_personal(personal_id, administrador_id):
    conexion = obtener_conexion()
    fila = conexion.execute(
        "SELECT * FROM personal_negocio WHERE id = ? AND administrador_id = ?",
        (personal_id, administrador_id),
    ).fetchone()
    conexion.close()
    return fila


def crear_personal(administrador_id, negocio_id, datos):
    """Crea personal SIN login (usuario_id NULL). Devuelve (personal_id, error)."""
    campos, error = _validar_ficha(datos)
    if error:
        return None, error
    conexion = obtener_conexion()
    try:
        if not _negocio_del_dueno(conexion, negocio_id, administrador_id):
            return None, "Ese negocio no es tuyo."
        columnas = ", ".join(_CAMPOS_FICHA)
        marcas = ", ".join("?" for _ in _CAMPOS_FICHA)
        cursor = conexion.execute(
            f"""
            INSERT INTO personal_negocio (administrador_id, negocio_id, usuario_id, {columnas}, activo, creado_en)
            VALUES (?, ?, NULL, {marcas}, 1, ?)
            """,
            (administrador_id, int(negocio_id), *[campos[c] for c in _CAMPOS_FICHA], _ahora_iso()),
        )
        conexion.commit()
        return cursor.lastrowid, None
    finally:
        conexion.close()


def editar_personal(personal_id, administrador_id, datos):
    """Actualiza la ficha. No toca usuarios.correo (login). Devuelve (ok, mensaje)."""
    campos, error = _validar_ficha(datos)
    if error:
        return False, error
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic()
        fila = conexion.execute(
            "SELECT id, negocio_id FROM personal_negocio WHERE id = ? AND administrador_id = ?",
            (personal_id, administrador_id),
        ).fetchone()
        if not fila:
            conexion.rollback()
            return False, "Esa persona no está en tu nómina."
        asignaciones = ", ".join(f"{c} = ?" for c in _CAMPOS_FICHA)
        conexion.execute(
            f"UPDATE personal_negocio SET {asignaciones} WHERE id = ? AND administrador_id = ?",
            (*[campos[c] for c in _CAMPOS_FICHA], personal_id, administrador_id),
        )
        conexion.commit()
        return True, f"Datos de {campos['nombre']} guardados."
    finally:
        conexion.close()


def alternar_activo_personal(personal_id, administrador_id):
    """Nómina -> Equipo: activa/desactiva la ficha y, si tiene login, también la cuenta.

    Devuelve (ok, nuevo_estado, mensaje).
    """
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic()
        fila = conexion.execute(
            "SELECT id, usuario_id, activo, nombre FROM personal_negocio WHERE id = ? AND administrador_id = ?",
            (personal_id, administrador_id),
        ).fetchone()
        if not fila:
            conexion.rollback()
            return False, None, "Esa persona no está en tu nómina."
        nuevo = 0 if int(fila["activo"] or 0) else 1
        conexion.execute(
            "UPDATE personal_negocio SET activo = ? WHERE id = ? AND administrador_id = ?",
            (nuevo, personal_id, administrador_id),
        )
        if fila["usuario_id"] is not None:
            conexion.execute(
                """
                UPDATE usuarios SET activo = ?
                WHERE id = ? AND tipo_usuario = 'empleado'
                  AND negocio_id IN (SELECT id FROM negocios WHERE administrador_id = ?)
                """,
                (nuevo, fila["usuario_id"], administrador_id),
            )
        conexion.commit()
        return True, nuevo, f"{fila['nombre']} {'activado' if nuevo else 'desactivado'}."
    finally:
        conexion.close()


# ---------------- turnos_plantilla ----------------

def listar_turnos_plantilla(administrador_id, negocio_id=None, solo_activos=False):
    where = ["t.administrador_id = ?"]
    params = [administrador_id]
    if negocio_id:
        where.append("t.negocio_id = ?")
        params.append(int(negocio_id))
    if solo_activos:
        where.append("t.activo = 1")
    conexion = obtener_conexion()
    filas = conexion.execute(
        f"""
        SELECT t.*, negocios.nombre AS negocio_nombre
        FROM turnos_plantilla t
        JOIN negocios ON negocios.id = t.negocio_id
        WHERE {" AND ".join(where)}
        ORDER BY t.activo DESC, t.es_descanso ASC, t.hora_inicio ASC, t.nombre ASC
        """,
        params,
    ).fetchall()
    conexion.close()
    return [dict(f) for f in filas]


def crear_turno_plantilla(administrador_id, negocio_id, nombre, hora_inicio, hora_fin,
                          es_descanso=False, valor_turno=None):
    """Crea una plantilla de turno. Devuelve (turno_id, error)."""
    nombre = (nombre or "").strip()[:40]
    if not nombre:
        return None, "Ponle un nombre al turno (ej: Mañana, Noche)."
    hora_inicio = (hora_inicio or "").strip()
    hora_fin = (hora_fin or "").strip()
    if es_descanso:
        hora_inicio = hora_fin = ""
        horas = 0
    else:
        horas = calcular_horas(hora_inicio, hora_fin)
        if horas is None:
            return None, "Revisa las horas del turno (formato HH:MM y distintas entre sí)."
    valor = None
    if valor_turno not in (None, ""):
        try:
            valor = int(str(valor_turno).replace(".", "").replace(",", "").replace("$", "").strip())
        except ValueError:
            return None, "El valor del turno debe ser un número."
        if valor < 0 or valor > MAX_VALOR_BASE:
            return None, "El valor del turno no es válido."
    conexion = obtener_conexion()
    try:
        if not _negocio_del_dueno(conexion, negocio_id, administrador_id):
            return None, "Ese negocio no es tuyo."
        cursor = conexion.execute(
            """
            INSERT INTO turnos_plantilla
                (administrador_id, negocio_id, nombre, hora_inicio, hora_fin, horas, es_descanso, valor_turno, activo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (administrador_id, int(negocio_id), nombre, hora_inicio, hora_fin, horas,
             1 if es_descanso else 0, valor),
        )
        conexion.commit()
        return cursor.lastrowid, None
    finally:
        conexion.close()


def alternar_turno_plantilla(turno_id, administrador_id):
    conexion = obtener_conexion()
    try:
        fila = conexion.execute(
            "SELECT activo FROM turnos_plantilla WHERE id = ? AND administrador_id = ?",
            (turno_id, administrador_id),
        ).fetchone()
        if not fila:
            return False, "Ese turno no es tuyo."
        nuevo = 0 if int(fila["activo"] or 0) else 1
        conexion.execute(
            "UPDATE turnos_plantilla SET activo = ? WHERE id = ? AND administrador_id = ?",
            (nuevo, turno_id, administrador_id),
        )
        conexion.commit()
        return True, "Turno activado." if nuevo else "Turno desactivado."
    finally:
        conexion.close()


# ---------------- horarios_empleados ----------------

def _misma_persona_sql():
    """Filtro de 'la misma persona' entre sedes del dueño: misma ficha, mismo login o mismo documento."""
    return (
        "(p.id = ? OR (p.usuario_id IS NOT NULL AND p.usuario_id = ?) "
        "OR (p.documento <> '' AND p.documento = ? AND p.tipo_documento = ?))"
    )


def _cruce_de_turno(conexion, administrador_id, persona, fecha_iso, hora_inicio, hora_fin, excluir_ids=()):
    """Devuelve el turno que se cruza con el nuevo, o None. Revisa el día anterior y el siguiente."""
    nuevo = _intervalo(fecha_iso, hora_inicio, hora_fin)
    if nuevo is None:
        return None
    dia = date.fromisoformat(fecha_iso)
    filas = conexion.execute(
        f"""
        SELECT h.id, h.fecha, h.hora_inicio, h.hora_fin, negocios.nombre AS negocio_nombre
        FROM horarios_empleados h
        JOIN personal_negocio p ON p.id = h.personal_id
        JOIN negocios ON negocios.id = h.negocio_id
        WHERE h.administrador_id = ? AND {_misma_persona_sql()}
          AND h.fecha >= ? AND h.fecha <= ?
          AND h.hora_inicio <> '' AND h.estado <> 'descanso'
        """,
        (administrador_id, persona["id"], persona["usuario_id"], persona["documento"] or "",
         persona["tipo_documento"] or "CC",
         (dia - timedelta(days=1)).isoformat(), (dia + timedelta(days=1)).isoformat()),
    ).fetchall()
    for fila in filas:
        if fila["id"] in excluir_ids:
            continue
        otro = _intervalo(fila["fecha"], fila["hora_inicio"], fila["hora_fin"])
        if otro and nuevo[0] < otro[1] and otro[0] < nuevo[1]:
            return fila
    return None


def _persona_del_dueno(conexion, personal_id, administrador_id):
    return conexion.execute(
        "SELECT * FROM personal_negocio WHERE id = ? AND administrador_id = ?",
        (personal_id, administrador_id),
    ).fetchone()


def asignar_horario(administrador_id, personal_id, fecha_iso, hora_inicio="", hora_fin="", turno_id=None,
                    estado="programado", negocio_id=None, nota="", reemplazar_celda=False):
    """Asigna un turno a una persona en una fecha. Devuelve (horario_id, error).

    Con turno_id usa las horas de la plantilla. Rechaza turnos que se crucen con
    otro de la misma persona (también en otra sede del mismo dueño, y turnos que
    cruzan la medianoche). Con reemplazar_celda, primero borra los turnos de esa
    persona, fecha y sede (modo brocha).
    """
    try:
        date.fromisoformat(fecha_iso)
    except (TypeError, ValueError):
        return None, "La fecha no es válida."
    if estado not in ESTADOS_HORARIO:
        return None, "Estado de turno no válido."
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic()
        persona = _persona_del_dueno(conexion, personal_id, administrador_id)
        if not persona:
            conexion.rollback()
            return None, "Esa persona no está en tu nómina."
        negocio_id = int(negocio_id or persona["negocio_id"])
        if not _negocio_del_dueno(conexion, negocio_id, administrador_id):
            conexion.rollback()
            return None, "Ese negocio no es tuyo."
        plantilla = None
        if turno_id:
            plantilla = conexion.execute(
                "SELECT * FROM turnos_plantilla WHERE id = ? AND administrador_id = ? AND activo = 1",
                (int(turno_id), administrador_id),
            ).fetchone()
            if not plantilla:
                conexion.rollback()
                return None, "Ese turno no existe o está desactivado."
            hora_inicio, hora_fin = plantilla["hora_inicio"], plantilla["hora_fin"]
            if plantilla["es_descanso"]:
                estado = "descanso"
        if estado == "descanso":
            hora_inicio = hora_fin = ""
            horas = 0
        else:
            horas = calcular_horas(hora_inicio, hora_fin)
            if horas is None:
                conexion.rollback()
                return None, "Revisa las horas del turno."

        excluir = ()
        if reemplazar_celda:
            excluir = tuple(
                f["id"] for f in conexion.execute(
                    "SELECT id FROM horarios_empleados WHERE administrador_id = ? AND personal_id = ? "
                    "AND fecha = ? AND negocio_id = ?",
                    (administrador_id, personal_id, fecha_iso, negocio_id),
                ).fetchall()
            )
        if horas:
            cruce = _cruce_de_turno(conexion, administrador_id, persona, fecha_iso, hora_inicio, hora_fin, excluir)
            if cruce:
                conexion.rollback()
                return None, (f"Se cruza con otro turno de {persona['nombre']} el {cruce['fecha']} "
                              f"({cruce['hora_inicio']}-{cruce['hora_fin']}, {cruce['negocio_nombre']}).")
        for horario_id in excluir:
            conexion.execute(
                "DELETE FROM horarios_empleados WHERE id = ? AND administrador_id = ?", (horario_id, administrador_id)
            )
        cursor = conexion.execute(
            """
            INSERT INTO horarios_empleados
                (administrador_id, negocio_id, personal_id, fecha, turno_id, hora_inicio, hora_fin, horas,
                 estado, nota, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (administrador_id, negocio_id, personal_id, fecha_iso, plantilla["id"] if plantilla else None,
             hora_inicio, hora_fin, horas, estado, (nota or "").strip()[:200], _ahora_iso()),
        )
        nuevo_id = cursor.lastrowid
        conexion.commit()
        return nuevo_id, None
    finally:
        conexion.close()


def borrar_celda(administrador_id, personal_id, fecha_iso, negocio_id):
    conexion = obtener_conexion()
    try:
        cursor = conexion.execute(
            "DELETE FROM horarios_empleados WHERE administrador_id = ? AND personal_id = ? AND fecha = ? "
            "AND negocio_id = ?",
            (administrador_id, personal_id, fecha_iso, int(negocio_id)),
        )
        conexion.commit()
        return cursor.rowcount or 0
    finally:
        conexion.close()


def marcar_estado_celda(administrador_id, personal_id, fecha_iso, negocio_id, estado):
    """Cambia el estado (programado/cumplido/falta/reemplazo) de los turnos de una celda."""
    if estado not in ("programado", "cumplido", "falta", "reemplazo"):
        return 0
    conexion = obtener_conexion()
    try:
        cursor = conexion.execute(
            "UPDATE horarios_empleados SET estado = ? WHERE administrador_id = ? AND personal_id = ? "
            "AND fecha = ? AND negocio_id = ? AND estado <> 'descanso'",
            (estado, administrador_id, personal_id, fecha_iso, int(negocio_id)),
        )
        conexion.commit()
        return cursor.rowcount or 0
    finally:
        conexion.close()


def pintar_celda(administrador_id, personal_id, fecha_iso, negocio_id, accion, turno_id=None):
    """Modo brocha. accion: 'turno' (con turno_id), 'borrar', 'descanso', 'programado',
    'cumplido' o 'falta'. Devuelve (ok, mensaje)."""
    conexion = obtener_conexion()
    persona = _persona_del_dueno(conexion, personal_id, administrador_id)
    negocio = _negocio_del_dueno(conexion, negocio_id, administrador_id)
    conexion.close()
    if not persona or not negocio:
        return False, "Esa persona o esa sede no son tuyas."
    try:
        date.fromisoformat(fecha_iso)
    except (TypeError, ValueError):
        return False, "La fecha no es válida."
    if accion == "turno":
        _id, error = asignar_horario(administrador_id, personal_id, fecha_iso, turno_id=turno_id,
                                     negocio_id=negocio["id"], reemplazar_celda=True)
        return (False, error) if error else (True, "Turno asignado.")
    if accion == "descanso":
        _id, error = asignar_horario(administrador_id, personal_id, fecha_iso, estado="descanso",
                                     negocio_id=negocio["id"], reemplazar_celda=True)
        return (False, error) if error else (True, "Descanso marcado.")
    if accion == "borrar":
        borrar_celda(administrador_id, personal_id, fecha_iso, negocio["id"])
        return True, "Celda borrada."
    if accion in ("programado", "cumplido", "falta"):
        if not marcar_estado_celda(administrador_id, personal_id, fecha_iso, negocio["id"], accion):
            return False, "Primero asigna un turno en esa celda."
        return True, "Estado actualizado."
    return False, "Acción no válida."


def listar_horarios(administrador_id, desde, hasta, negocio_id=None):
    where = ["h.administrador_id = ?", "h.fecha >= ?", "h.fecha <= ?"]
    params = [administrador_id, desde, hasta]
    if negocio_id:
        where.append("h.negocio_id = ?")
        params.append(int(negocio_id))
    conexion = obtener_conexion()
    filas = conexion.execute(
        f"""
        SELECT h.id, h.personal_id, h.negocio_id, h.fecha, h.turno_id, h.hora_inicio, h.hora_fin, h.horas,
               h.estado, h.nota, t.nombre AS turno_nombre
        FROM horarios_empleados h
        LEFT JOIN turnos_plantilla t ON t.id = h.turno_id
        WHERE {" AND ".join(where)}
        ORDER BY h.fecha ASC, h.hora_inicio ASC
        """,
        params,
    ).fetchall()
    conexion.close()
    return [dict(f) for f in filas]


def horarios_de_usuario(usuario_id, desde, hasta):
    """Turnos propios de un empleado con login. Solo datos del turno: nada de pagos ni documentos."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT h.fecha, h.hora_inicio, h.hora_fin, h.horas, h.estado,
               t.nombre AS turno_nombre, negocios.nombre AS negocio_nombre
        FROM horarios_empleados h
        JOIN personal_negocio p ON p.id = h.personal_id AND p.administrador_id = h.administrador_id
        JOIN negocios ON negocios.id = h.negocio_id
        LEFT JOIN turnos_plantilla t ON t.id = h.turno_id
        WHERE p.usuario_id = ? AND h.fecha >= ? AND h.fecha <= ?
        ORDER BY h.fecha ASC, h.hora_inicio ASC
        """,
        (usuario_id, desde, hasta),
    ).fetchall()
    conexion.close()
    return [dict(f) for f in filas]
