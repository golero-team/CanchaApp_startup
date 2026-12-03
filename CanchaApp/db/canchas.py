"""Operaciones de base de datos para canchas, tarifas por horario, agenda unificada y reservas."""

from datetime import date, timedelta
import sqlite3
from urllib.parse import quote

from config import (
    ESTADOS_PAGO,
    HORAS_DISPONIBLES,
    HORAS_MIN_CANCELACION,
    METODOS_PAGO,
    METODO_PAGO_HISTORICO,
    ahora_colombia,
    fecha_hora_colombia,
    hoy_colombia,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)
from db.connection import obtener_conexion
from db.reservas import formatear_resumen_calificacion, obtener_resumen_calificaciones_cancha


def _solo_digitos(valor):
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def _metodo_pago_valido(metodo):
    return metodo if metodo in METODOS_PAGO else METODO_PAGO_HISTORICO


def _nombre_cancha_sql():
    return (
        "CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) "
        "THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END"
    )


def construir_enlace_comprobante_whatsapp(
    nombre_negocio,
    nombre_cancha,
    fecha_iso,
    hora_hm,
    precio,
    pagado,
    telefono,
    confirmada=False,
    nombre_cliente="",
    duracion_min=60,
):
    """Devuelve un enlace wa.me con el comprobante digital estructurado de la reserva."""
    tel_wa = telefono_whatsapp_co(telefono)
    if not tel_wa:
        return ""
    precio = max(0, int(precio or 0))
    pagado = max(0, min(int(pagado or 0), precio))
    saldo = max(0, precio - pagado)
    estado = "Confirmada 100%" if confirmada else "Reservada (pendiente de confirmación)"
    lineas = [
        f"*{nombre_negocio or 'Ready Match'}*",
        "Comprobante de reserva",
        "",
        f"Cliente: {nombre_cliente or 'Cliente'}",
        f"Cancha: {nombre_cancha}",
        f"Fecha: {fecha_iso}",
        f"Hora: {hora_hm} · Duración: {duracion_min} minutos",
        f"Valor total: ${precio:,}".replace(",", "."),
        f"Pagado / abonado: ${pagado:,}".replace(",", "."),
        f"Saldo pendiente en cancha: ${saldo:,}".replace(",", "."),
        f"Estado: {estado}",
        "",
        "¡Te esperamos! — Ready Match",
    ]
    return f"https://wa.me/{tel_wa}?text={quote(chr(10).join(lineas), safe='')}"


# ---------------- DEPORTES POR ESTABLECIMIENTO ----------------

def guardar_deportes_cancha(cancha_id, deporte_principal, deportes_extra=None):
    """Registra los deportes disponibles en un establecimiento (principal + adicionales)."""
    lista = [deporte_principal]
    if deportes_extra:
        for dep in deportes_extra:
            if dep and dep not in lista:
                lista.append(dep)

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    # Solo se reemplazan los deportes; las fotos se gestionan en agregar/eliminar_foto_cancha.
    cursor.execute("DELETE FROM cancha_deportes WHERE cancha_id = ?", (cancha_id,))
    for dep in lista:
        cursor.execute(
            "INSERT INTO cancha_deportes (cancha_id, deporte) VALUES (?, ?)",
            (cancha_id, dep),
        )
    conexion.commit()
    conexion.close()


def obtener_deportes_de_cancha(cancha_id, deporte_principal="Fútbol"):
    """Devuelve la lista ordenada de deportes ofrecidos por una cancha."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT deporte FROM cancha_deportes WHERE cancha_id = ? ORDER BY id ASC",
        (cancha_id,),
    ).fetchall()
    conexion.close()

    deportes = [f["deporte"] for f in filas]
    if deporte_principal and deporte_principal not in deportes:
        deportes.insert(0, deporte_principal)
    return deportes


# ---------------- TARIFAS POR HORARIO (FASE 3) ----------------

def obtener_tarifas_cancha(cancha_id):
    """Devuelve las tarifas configuradas por día y franja horaria de una cancha."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT * FROM tarifas_cancha WHERE cancha_id = ? ORDER BY hora_inicio ASC, id ASC",
        (cancha_id,),
    ).fetchall()
    conexion.close()
    return filas


def crear_tarifa_cancha(cancha_id, administrador_id, dias_lista, hora_inicio, hora_fin, precio):
    """Crea una tarifa validando propiedad, precio positivo y que no se solape con otra."""
    if precio <= 0:
        return False, "El precio debe ser mayor a cero."
    if hora_inicio > hora_fin or hora_inicio not in HORAS_DISPONIBLES or hora_fin not in HORAS_DISPONIBLES:
        return False, "El rango de horas no es válido."

    dias_unicos = sorted({int(d) for d in dias_lista if str(d).isdigit() and 0 <= int(d) <= 6})
    if not dias_unicos:
        return False, "Selecciona al menos un día de la semana."

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cancha = cursor.execute(
        "SELECT id FROM canchas WHERE id = ? AND administrador_id = ?",
        (cancha_id, administrador_id),
    ).fetchone()
    if not cancha:
        conexion.close()
        return False, "No puedes modificar tarifas de una cancha que no te pertenece."

    # Validamos que no haya solapamiento de día + franja horaria con tarifas existentes
    existentes = cursor.execute(
        "SELECT dias_semana, hora_inicio, hora_fin FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchall()
    dias_set = set(dias_unicos)
    for tar in existentes:
        tar_dias = {int(x) for x in tar["dias_semana"].split(",") if x.isdigit()}
        if dias_set & tar_dias:
            # Dos rangos cerrados [a, b] y [c, d] se solapan si a <= d y c <= b
            if hora_inicio <= tar["hora_fin"] and tar["hora_inicio"] <= hora_fin:
                conexion.close()
                return False, "Ese rango horario se cruza con otra tarifa en los mismos días."

    cursor.execute(
        """
        INSERT INTO tarifas_cancha (cancha_id, dias_semana, hora_inicio, hora_fin, precio)
        VALUES (?, ?, ?, ?, ?)
        """,
        (cancha_id, ",".join(str(d) for d in dias_unicos), hora_inicio, hora_fin, int(precio)),
    )
    conexion.commit()
    conexion.close()
    return True, "Tarifa guardada correctamente."


def eliminar_tarifa_cancha(tarifa_id, administrador_id):
    """Elimina una tarifa solo si pertenece a una cancha del administrador."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        """
        SELECT tarifas_cancha.id
        FROM tarifas_cancha
        JOIN canchas ON tarifas_cancha.cancha_id = canchas.id
        WHERE tarifas_cancha.id = ? AND canchas.administrador_id = ?
        """,
        (tarifa_id, administrador_id),
    ).fetchone()
    if not fila:
        conexion.close()
        return False
    cursor.execute("DELETE FROM tarifas_cancha WHERE id = ?", (tarifa_id,))
    conexion.commit()
    conexion.close()
    return True


def _hora_a_minutos(hora_hm):
    """'HH:MM' -> minutos desde medianoche, o None si no es válido."""
    try:
        h, m = str(hora_hm).strip().split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _hora_dentro(hora_hm, inicio, fin):
    """True si inicio <= hora_hm <= fin (strings HH:MM; vacíos se ignoran)."""
    if not inicio or not fin:
        return False
    h = _hora_a_minutos(hora_hm)
    i = _hora_a_minutos(inicio)
    f = _hora_a_minutos(fin)
    if h is None or i is None or f is None:
        return False
    return i <= h <= f


def negocio_horario(cancha_id=None, negocio_id=None, conexion_externa=None):
    """Devuelve (hora_apertura, hora_cierre) del negocio; ('','') si no aplica."""
    conexion = conexion_externa or obtener_conexion()
    cerrar = conexion_externa is None
    try:
        if negocio_id is None and cancha_id is not None:
            fila = conexion.execute("SELECT negocio_id FROM canchas WHERE id = ?", (cancha_id,)).fetchone()
            negocio_id = fila["negocio_id"] if fila else None
        apertura = ""
        cierre = ""
        if negocio_id is not None:
            n = conexion.execute(
                "SELECT hora_apertura, hora_cierre FROM negocios WHERE id = ?", (negocio_id,)
            ).fetchone()
            if n:
                apertura = n["hora_apertura"] or ""
                cierre = n["hora_cierre"] or ""
        return apertura, cierre
    finally:
        if cerrar:
            conexion.close()


def hora_dentro_horario_negocio(hora_hm, cancha_id=None, negocio_id=None, conexion_externa=None):
    """True si hora_hm está dentro de [hora_apertura, hora_cierre] del negocio. Sin rango definido -> True."""
    apertura, cierre = negocio_horario(cancha_id=cancha_id, negocio_id=negocio_id, conexion_externa=conexion_externa)
    if not apertura or not cierre:
        return True
    return _hora_dentro(hora_hm, apertura, cierre)


def calcular_precio_turno(cancha_id, fecha_iso, hora_hm, precio_base=None, conexion_externa=None):
    """Calcula el precio aplicable según:
    1) tarifas por día/hora personalizadas (tarifas_cancha),
    2) doble tarifa horaria de la cancha: franja 2 (precio_hora_2) si cae en [franja2_inicio, franja2_fin],
    3) franja 1 base (precio / precio_hora)."""
    cerrar = conexion_externa is None
    conexion = conexion_externa or obtener_conexion()

    franja2 = None
    if cancha_id is not None:
        fila_cancha = conexion.execute(
            "SELECT precio, precio_hora_2, franja2_inicio, franja2_fin FROM canchas WHERE id = ?",
            (cancha_id,),
        ).fetchone()
        if fila_cancha:
            if precio_base is None:
                precio_base = int(fila_cancha["precio"] or 0)
            franja2 = (
                int(fila_cancha["precio_hora_2"] or 0),
                fila_cancha["franja2_inicio"] or "",
                fila_cancha["franja2_fin"] or "",
            )
    if precio_base is None:
        precio_base = 0

    try:
        dia_semana = date.fromisoformat(fecha_iso).weekday()
    except ValueError:
        if cerrar:
            conexion.close()
        return int(precio_base)

    tarifas = conexion.execute(
        "SELECT dias_semana, hora_inicio, hora_fin, precio FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchall()
    if cerrar:
        conexion.close()

    # 1) Tarifas por día/hora personalizadas (máxima prioridad, comportamiento existente)
    for tar in tarifas:
        dias = {int(x) for x in tar["dias_semana"].split(",") if x.isdigit()}
        if dia_semana in dias and tar["hora_inicio"] <= hora_hm <= tar["hora_fin"]:
            return int(tar["precio"])

    # 2) Franja 2 de la cancha (tarifa nocturna / pico)
    if franja2 and franja2[0] > 0 and _hora_dentro(hora_hm, franja2[1], franja2[2]):
        return int(franja2[0])

    # 3) Franja 1 base
    return int(precio_base)


def obtener_precio_minimo_cancha(cancha_id, precio_base):
    """Devuelve el precio más bajo disponible (base o tarifa especial) para mostrar 'Desde $X'."""
    conexion = obtener_conexion()
    fila = conexion.execute(
        "SELECT MIN(precio) AS minimo, COUNT(*) AS total FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchone()
    conexion.close()

    if fila and fila["total"] > 0 and fila["minimo"] is not None:
        return min(int(precio_base), int(fila["minimo"])), True
    return int(precio_base), False


# ---------------- CRUD DE CANCHAS ----------------

def crear_cancha(
    nombre,
    direccion,
    precio,
    tipo_futbol,
    imagen,
    administrador_id,
    deporte="Fútbol",
    deportes_extra=None,
    tipo_cancha="Sintética",
    descripcion="",
    caracteristicas="",
    telefono="",
    negocio_id=None,
    franja1_inicio="",
    franja1_fin="",
    franja2_inicio="",
    franja2_fin="",
    precio_hora_2=0,
):
    """Registra una cancha dentro de un negocio, asociada a su administrador."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        INSERT INTO canchas (
            nombre, direccion, precio, tipo_futbol, imagen, administrador_id,
            deporte, tipo_cancha, descripcion, caracteristicas, telefono, negocio_id,
            franja1_inicio, franja1_fin, franja2_inicio, franja2_fin, precio_hora_2
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            nombre,
            direccion,
            precio,
            tipo_futbol,
            imagen,
            administrador_id,
            deporte,
            tipo_cancha,
            descripcion,
            caracteristicas,
            telefono,
            negocio_id,
            franja1_inicio,
            franja1_fin,
            franja2_inicio,
            franja2_fin,
            int(precio_hora_2 or 0),
        ),
    )
    cancha_id = cursor.lastrowid
    conexion.commit()
    conexion.close()
    guardar_deportes_cancha(cancha_id, deporte, deportes_extra)
    return cancha_id


def obtener_todas_las_canchas(
    tipo_futbol=None,
    busqueda=None,
    deporte=None,
    fecha=None,
    hora=None,
    precio_min=None,
    precio_max=None,
    tipo_cancha=None,
    ubicacion=None,
    solo_favoritas_usuario_id=None,
):
    """Consulta canchas con filtros combinables reales sobre la agenda unificada."""
    conexion = obtener_conexion()
    consulta = """
        SELECT canchas.*, usuarios.nombre AS nombre_administrador,
               negocios.nombre AS negocio_nombre, negocios.logo AS negocio_logo,
               negocios.color AS negocio_color
        FROM canchas
        JOIN usuarios ON canchas.administrador_id = usuarios.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE 1 = 1
    """
    parametros = []

    if solo_favoritas_usuario_id:
        consulta += " AND canchas.id IN (SELECT cancha_id FROM favoritos WHERE usuario_id = ?)"
        parametros.append(solo_favoritas_usuario_id)

    if deporte:
        consulta += """
            AND (
                canchas.deporte = ?
                OR canchas.id IN (SELECT cancha_id FROM cancha_deportes WHERE deporte = ?)
            )
        """
        parametros.extend([deporte, deporte])

    if tipo_futbol:
        consulta += " AND canchas.tipo_futbol = ?"
        parametros.append(tipo_futbol)

    if tipo_cancha:
        consulta += " AND canchas.tipo_cancha = ?"
        parametros.append(tipo_cancha)

    if busqueda:
        patron = f"%{busqueda.lower()}%"
        consulta += " AND (LOWER(canchas.nombre) LIKE ? OR LOWER(canchas.direccion) LIKE ? OR LOWER(canchas.descripcion) LIKE ? OR LOWER(COALESCE(negocios.nombre, '')) LIKE ?)"
        parametros.extend([patron, patron, patron, patron])

    if ubicacion:
        patron_ub = f"%{ubicacion.lower()}%"
        consulta += " AND LOWER(canchas.direccion) LIKE ?"
        parametros.append(patron_ub)

    if precio_min is not None:
        consulta += """
            AND (
                canchas.precio >= ?
                OR EXISTS (SELECT 1 FROM tarifas_cancha tc WHERE tc.cancha_id = canchas.id AND tc.precio >= ?)
            )
        """
        parametros.extend([int(precio_min), int(precio_min)])

    if precio_max is not None:
        consulta += """
            AND (
                canchas.precio <= ?
                OR EXISTS (SELECT 1 FROM tarifas_cancha tc WHERE tc.cancha_id = canchas.id AND tc.precio <= ?)
            )
        """
        parametros.extend([int(precio_max), int(precio_max)])

    # Filtro unificado de disponibilidad: el turno no debe estar bloqueado ni reservado
    if fecha and hora:
        consulta += """
            AND NOT EXISTS (
                SELECT 1 FROM horarios h
                WHERE h.cancha_id = canchas.id AND h.fecha = ? AND h.hora = ? AND h.bloqueado = 1
            )
            AND NOT EXISTS (
                SELECT 1 FROM reservas r
                WHERE r.cancha_id = canchas.id AND r.fecha = ? AND r.hora = ? AND r.estado IN ('confirmada', 'pendiente')
            )
        """
        parametros.extend([fecha, hora, fecha, hora])
    elif fecha:
        consulta += """
            AND (
                SELECT COUNT(*) FROM reservas r
                WHERE r.cancha_id = canchas.id AND r.fecha = ? AND r.estado IN ('confirmada', 'pendiente')
            ) + (
                SELECT COUNT(*) FROM horarios h
                WHERE h.cancha_id = canchas.id AND h.fecha = ? AND h.bloqueado = 1
            ) < ?
        """
        parametros.extend([fecha, fecha, len(HORAS_DISPONIBLES)])

    consulta += " ORDER BY canchas.id DESC"
    canchas = conexion.execute(consulta, parametros).fetchall()
    conexion.close()
    return canchas


def contar_horarios_disponibles_hoy(cancha_id):
    """Cuenta cuántos turnos libres quedan hoy (hora Colombia) en la agenda unificada."""
    hoy_iso = hoy_colombia().isoformat()
    franjas = obtener_agenda_dia(cancha_id, hoy_iso)
    return sum(1 for f in franjas if f["disponible_jugador"])


def _valor(fila, clave, defecto=""):
    """Lee un campo opcional de una fila SQLite sin fallar si la consulta no lo incluyó."""
    try:
        valor = fila[clave]
    except (IndexError, KeyError):
        return defecto
    return defecto if valor is None else valor


def enriquecer_cancha(cancha, fecha_hoy, favoritos_ids, deporte_contexto=None):
    """Prepara los datos listos para presentar una cancha (precio desde, disponibilidad real)."""
    deporte_principal = cancha["deporte"] if cancha["deporte"] else "Fútbol"
    deportes_ofrecidos = obtener_deportes_de_cancha(cancha["id"], deporte_principal)

    if deporte_contexto and deporte_contexto in deportes_ofrecidos and deporte_contexto != deporte_principal:
        deporte_visible = deporte_contexto
        modalidad_visible = "Multideporte"
    else:
        deporte_visible = deporte_principal
        modalidad_visible = cancha["tipo_futbol"]

    precio_desde, tiene_tarifas = obtener_precio_minimo_cancha(cancha["id"], cancha["precio"])
    disponibles_hoy = contar_horarios_disponibles_hoy(cancha["id"])
    # Si ya pasó el último turno de hoy, mostramos los turnos libres de mañana
    etiqueta_disp = f"{disponibles_hoy} hoy"
    if disponibles_hoy == 0:
        manana_iso = (hoy_colombia() + timedelta(days=1)).isoformat()
        disp_manana = sum(1 for f in obtener_agenda_dia(cancha["id"], manana_iso) if f["disponible_jugador"])
        disponibles_hoy = disp_manana
        etiqueta_disp = f"{disp_manana} mañana" if disp_manana > 0 else "Sin turnos"

    negocio_nombre = _valor(cancha, "negocio_nombre")
    nombre_cancha = cancha["nombre"]
    mismo_nombre = negocio_nombre.strip().lower() == nombre_cancha.strip().lower()
    nombre_completo = nombre_cancha if (not negocio_nombre or mismo_nombre) else f"{negocio_nombre} · {nombre_cancha}"
    calificacion = formatear_resumen_calificacion(obtener_resumen_calificaciones_cancha(cancha["id"]))

    return {
        "id": cancha["id"],
        "nombre": nombre_completo,
        "nombre_cancha": nombre_cancha,
        "negocio_id": _valor(cancha, "negocio_id", None),
        "negocio_nombre": negocio_nombre,
        "negocio_logo": _valor(cancha, "negocio_logo"),
        "negocio_color": _valor(cancha, "negocio_color", "#0066EE"),
        "mostrar_negocio": bool(negocio_nombre) and not mismo_nombre,
        "direccion": cancha["direccion"],
        "precio": cancha["precio"],
        "precio_desde": precio_desde,
        "tiene_tarifas": tiene_tarifas,
        "tipo_futbol": modalidad_visible,
        "deporte": deporte_visible,
        "deportes_ofrecidos": deportes_ofrecidos,
        "tipo_cancha": cancha["tipo_cancha"] if cancha["tipo_cancha"] else "Sintética",
        "descripcion": cancha["descripcion"] or "",
        "caracteristicas": cancha["caracteristicas"] or "",
        "telefono": cancha["telefono"] or "",
        "imagen": cancha["imagen"],
        "fotos": obtener_fotos_cancha(cancha["id"]),
        "disponibles": disponibles_hoy,
        "etiqueta_disponibles": etiqueta_disp,
        "es_favorita": cancha["id"] in favoritos_ids,
        "calificacion_promedio": calificacion["promedio"],
        "calificacion_total": calificacion["total"],
        "calificacion_texto": calificacion["texto"],
    }


def obtener_canchas_por_administrador(administrador_id):
    """Devuelve únicamente los establecimientos del administrador autenticado."""
    conexion = obtener_conexion()
    canchas = conexion.execute(
        """
        SELECT canchas.*, negocios.nombre AS negocio_nombre
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.administrador_id = ?
        ORDER BY canchas.id DESC
        """,
        (administrador_id,),
    ).fetchall()
    conexion.close()
    return canchas


def obtener_cancha_por_id(cancha_id):
    """Busca un establecimiento por su ID junto con el nombre de su administrador."""
    conexion = obtener_conexion()
    cancha = conexion.execute(
        """
        SELECT canchas.*, usuarios.nombre AS nombre_administrador,
               negocios.nombre AS negocio_nombre, negocios.logo AS negocio_logo,
               negocios.color AS negocio_color, negocios.slogan AS negocio_slogan,
               CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_completo
        FROM canchas
        JOIN usuarios ON canchas.administrador_id = usuarios.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.id = ?
        """,
        (cancha_id,),
    ).fetchone()
    conexion.close()
    return cancha


def actualizar_cancha(
    cancha_id,
    administrador_id,
    nombre,
    direccion,
    precio,
    tipo_futbol,
    imagen,
    deporte="Fútbol",
    deportes_extra=None,
    tipo_cancha="Sintética",
    descripcion="",
    caracteristicas="",
    telefono="",
    franja1_inicio=None,
    franja1_fin=None,
    franja2_inicio=None,
    franja2_fin=None,
    precio_hora_2=None,
):
    """Actualiza un escenario solo si pertenece al administrador indicado."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        UPDATE canchas
        SET nombre = ?, direccion = ?, precio = ?, tipo_futbol = ?, imagen = ?,
            deporte = ?, tipo_cancha = ?, descripcion = ?, caracteristicas = ?, telefono = ?,
            franja1_inicio = COALESCE(?, franja1_inicio),
            franja1_fin = COALESCE(?, franja1_fin),
            franja2_inicio = COALESCE(?, franja2_inicio),
            franja2_fin = COALESCE(?, franja2_fin),
            precio_hora_2 = COALESCE(?, precio_hora_2)
        WHERE id = ? AND administrador_id = ?
        """,
        (
            nombre,
            direccion,
            precio,
            tipo_futbol,
            imagen,
            deporte,
            tipo_cancha,
            descripcion,
            caracteristicas,
            telefono,
            franja1_inicio,
            franja1_fin,
            franja2_inicio,
            franja2_fin,
            precio_hora_2,
            cancha_id,
            administrador_id,
        ),
    )
    actualizadas = cursor.rowcount
    conexion.commit()
    conexion.close()
    if actualizadas > 0:
        guardar_deportes_cancha(cancha_id, deporte, deportes_extra)
        return True
    return False


def alternar_cancha_activa(cancha_id, administrador_id):
    """Activa/desactiva una cancha (no la borra). Devuelve el nuevo estado o None si no pertenece al admin."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        "SELECT activa FROM canchas WHERE id = ? AND administrador_id = ?", (cancha_id, administrador_id)
    ).fetchone()
    if not fila:
        conexion.close()
        return None
    nuevo = 0 if (fila["activa"] if fila["activa"] is not None else 1) else 1
    cursor.execute(
        "UPDATE canchas SET activa = ? WHERE id = ? AND administrador_id = ?", (nuevo, cancha_id, administrador_id)
    )
    conexion.commit()
    conexion.close()
    return bool(nuevo)


def eliminar_cancha(cancha_id, administrador_id):
    """Elimina un establecimiento y todas sus dependencias si pertenece al administrador."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    if not cursor.execute(
        "SELECT id FROM canchas WHERE id = ? AND administrador_id = ?",
        (cancha_id, administrador_id),
    ).fetchone():
        conexion.close()
        return False

    fijas_ids = [
        f["id"]
        for f in cursor.execute("SELECT id FROM reservas_fijas WHERE cancha_id = ?", (cancha_id,)).fetchall()
    ]
    if fijas_ids:
        ph = ",".join("?" for _ in fijas_ids)
        cursor.execute(f"DELETE FROM reservas_fijas_excepciones WHERE reserva_fija_id IN ({ph})", fijas_ids)
    cursor.execute("DELETE FROM reservas_fijas WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM tarifas_cancha WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM favoritos WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM cancha_fotos WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM reservas WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM horarios WHERE cancha_id = ?", (cancha_id,))
    cursor.execute("DELETE FROM cancha_deportes WHERE cancha_id = ?", (cancha_id,))
    cursor.execute(
        "DELETE FROM canchas WHERE id = ? AND administrador_id = ?",
        (cancha_id, administrador_id),
    )
    conexion.commit()
    conexion.close()
    return True


# ---------------- AGENDA UNIFICADA Y BLOQUEOS (FASE 1) ----------------

def _mapa_red_flags_negocio(conexion, negocio_id):
    """Índice de clientes del negocio para detectar inasistencias por id, usuario, teléfono o nombre."""
    mapa = {"id": {}, "usuario": {}, "tel": {}, "nombre": {}}
    if not negocio_id:
        return mapa
    filas = conexion.execute(
        """
        SELECT id, nombre, telefono, usuario_id, inasistencias, red_flag
        FROM clientes_negocio WHERE negocio_id = ?
        """,
        (negocio_id,),
    ).fetchall()
    for fila in filas:
        datos = dict(fila)
        mapa["id"].setdefault(fila["id"], datos)
        tel = _solo_digitos(fila["telefono"])
        if tel:
            mapa["tel"].setdefault(tel, datos)
        nombre = " ".join((fila["nombre"] or "").strip().split()).lower()
        if nombre:
            mapa["nombre"].setdefault(nombre, datos)
        if fila["usuario_id"]:
            mapa["usuario"].setdefault(fila["usuario_id"], datos)
    return mapa


def _red_flag_de_reserva(mapa, reserva):
    """Devuelve (red_flag, inasistencias) del cliente asociado a una reserva."""
    if not reserva:
        return 0, 0
    cliente = mapa["id"].get(reserva.get("cliente_id"))
    if not cliente and reserva.get("usuario_id"):
        cliente = mapa["usuario"].get(reserva["usuario_id"])
    if not cliente:
        tel = _solo_digitos(reserva.get("cliente_telefono") or reserva.get("telefono_reserva") or reserva.get("telefono_usuario"))
        if tel:
            cliente = mapa["tel"].get(tel)
    if not cliente:
        nombre = " ".join((reserva.get("cliente_nombre") or reserva.get("nombre_reserva") or reserva.get("nombre_usuario") or "").strip().split()).lower()
        if nombre:
            cliente = mapa["nombre"].get(nombre)
    if not cliente:
        return 0, 0
    return (1 if cliente.get("red_flag") else 0), int(cliente.get("inasistencias") or 0)


def _pagos_por_reserva(conexion, reserva_ids):
    """Suma real de movimientos en reserva_pagos y métodos usados por reserva."""
    if not reserva_ids:
        return {}
    marcas = ",".join("?" for _ in reserva_ids)
    filas = conexion.execute(
        f"""
        SELECT reserva_id, COALESCE(SUM(monto), 0) AS total,
               GROUP_CONCAT(DISTINCT metodo_pago) AS metodos
        FROM reserva_pagos
        WHERE reserva_id IN ({marcas})
        GROUP BY reserva_id
        """,
        list(reserva_ids),
    ).fetchall()
    return {
        f["reserva_id"]: {"total": int(f["total"] or 0), "metodos": f["metodos"] or ""}
        for f in filas
    }


def _cobrado_de_reserva(reserva, pago_info=None):
    """Cobrado real: movimientos de reserva_pagos; si no hay, respaldo en campos históricos."""
    precio = int(reserva.get("precio_aplicado") or reserva.get("precio_base") or reserva.get("precio") or 0)
    total = int((pago_info or {}).get("total") or 0)
    if total > 0:
        return min(total, precio)
    estado = (reserva.get("estado_pago") or "pendiente").lower()
    if estado == "pagado":
        return precio
    if estado == "abonado":
        return min(int(reserva.get("monto_abonado") or 0), precio)
    return 0


def obtener_agenda_dia(cancha_id, fecha_iso):
    """
    Fuente única de verdad de disponibilidad por día y hora para una cancha.
    Combina horarios (bloqueos), reservas activas (confirmada/pendiente), canceladas,
    inasistencias, pagos reales y alertas de inasistencia del cliente.
    """
    conexion = obtener_conexion()
    cancha = conexion.execute(
        """
        SELECT canchas.precio, canchas.negocio_id, canchas.nombre AS cancha_nombre,
               canchas.administrador_id,
               negocios.nombre AS negocio_nombre, negocios.telefono AS negocio_telefono
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.id = ?
        """,
        (cancha_id,),
    ).fetchone()
    if not cancha:
        conexion.close()
        return []
    precio_base = int(cancha["precio"])
    negocio_id = cancha["negocio_id"]
    nombre_negocio = cancha["negocio_nombre"] or cancha["cancha_nombre"] or "Ready Match"

    # Filtrar franjas al horario maestro del negocio [hora_apertura, hora_cierre]
    horas_rango = list(HORAS_DISPONIBLES)
    if negocio_id is not None:
        _n = conexion.execute("SELECT hora_apertura, hora_cierre FROM negocios WHERE id = ?", (negocio_id,)).fetchone()
        _ap = (_n["hora_apertura"] or "") if _n else ""
        _ci = (_n["hora_cierre"] or "") if _n else ""
        if _ap and _ci:
            horas_rango = [h for h in HORAS_DISPONIBLES if _hora_dentro(h, _ap, _ci)]

    bloqueos = {
        h["hora"]: h["id"]
        for h in conexion.execute(
            "SELECT id, hora FROM horarios WHERE cancha_id = ? AND fecha = ? AND bloqueado = 1",
            (cancha_id, fecha_iso),
        ).fetchall()
    }

    reservas_dia = conexion.execute(
        """
        SELECT reservas.*, usuarios.nombre AS nombre_usuario, usuarios.telefono AS telefono_usuario
        FROM reservas
        JOIN usuarios ON reservas.usuario_id = usuarios.id
        WHERE reservas.cancha_id = ? AND reservas.fecha = ?
        ORDER BY reservas.id DESC
        """,
        (cancha_id, fecha_iso),
    ).fetchall()

    activas = {}
    canceladas = {}
    no_asistio = {}
    for r in reservas_dia:
        hora = r["hora"]
        if r["estado"] in ("confirmada", "pendiente") and hora not in activas:
            activas[hora] = dict(r)
        elif r["estado"] == "cancelada" and hora not in canceladas:
            canceladas[hora] = dict(r)
        elif r["estado"] == "no_asistio" and hora not in no_asistio:
            no_asistio[hora] = dict(r)

    pagos = _pagos_por_reserva(conexion, [r["id"] for r in activas.values()])
    mapa_red = _mapa_red_flags_negocio(conexion, negocio_id)
    ahora = ahora_colombia()

    franjas = []
    for hora in horas_rango:
        precio_turno = calcular_precio_turno(cancha_id, fecha_iso, hora, precio_base, conexion)
        dt_turno = fecha_hora_colombia(fecha_iso, hora)
        pasado = dt_turno <= ahora

        reserva_activa = activas.get(hora)
        bloqueo_id = bloqueos.get(hora)
        reserva_cancelada = canceladas.get(hora)
        reserva_no_asistio = no_asistio.get(hora)

        if reserva_activa:
            estado = "reservado"
            info_pago = pagos.get(reserva_activa["id"], {})
            cobrado = _cobrado_de_reserva(reserva_activa, info_pago)
            precio_reserva = int(reserva_activa.get("precio_aplicado") or precio_turno)
            red_flag, inasistencias = _red_flag_de_reserva(mapa_red, reserva_activa)
            reserva_activa.update({
                "total_pagado": cobrado,
                "saldo_pendiente": max(0, precio_reserva - cobrado),
                "metodos_pago": info_pago.get("metodos", ""),
                "red_flag": red_flag,
                "inasistencias": inasistencias,
                "telefono_cliente": reserva_activa.get("telefono_reserva") or reserva_activa.get("telefono_usuario") or "",
                "nombre_cliente_mostrar": reserva_activa.get("cliente_nombre") or reserva_activa.get("nombre_reserva") or reserva_activa.get("nombre_usuario") or "Cliente",
            })
            reserva_activa["wa_comprobante"] = construir_enlace_comprobante_whatsapp(
                nombre_negocio=nombre_negocio,
                nombre_cancha=cancha["cancha_nombre"],
                fecha_iso=fecha_iso,
                hora_hm=hora,
                precio=precio_reserva,
                pagado=cobrado,
                telefono=reserva_activa["telefono_cliente"],
                confirmada=bool(reserva_activa.get("confirmada_por_dueno")),
                nombre_cliente=reserva_activa["nombre_cliente_mostrar"],
            )
        elif bloqueo_id:
            estado = "bloqueado"
        elif reserva_no_asistio:
            estado = "no_asistio"
            reserva_no_asistio["nombre_cliente_mostrar"] = (
                reserva_no_asistio.get("cliente_nombre")
                or reserva_no_asistio.get("nombre_reserva")
                or "Cliente"
            )
        elif reserva_cancelada:
            estado = "cancelado"
        else:
            estado = "libre"

        # Para jugadores: libre, cancelado o no_asistio (ya liberado) y en el futuro
        disponible_jugador = (estado in ("libre", "cancelado", "no_asistio")) and not pasado

        franjas.append({
            "fecha": fecha_iso,
            "hora": hora,
            "estado": estado,
            "precio": precio_turno,
            "pasado": pasado,
            "disponible_jugador": disponible_jugador,
            "bloqueo_id": bloqueo_id,
            "reserva": reserva_activa,
            "cancelada": reserva_cancelada,
            "no_asistio_reserva": reserva_no_asistio,
        })

    conexion.close()
    return franjas


def obtener_parrilla_horaria(administrador_id, fecha_iso, negocio_id=None, cancha_id=None):
    """Matriz hora x cancha activa para la Vista Parrilla Horaria del panel."""
    conexion = obtener_conexion()
    where = ["canchas.administrador_id = ?", "COALESCE(canchas.activa, 1) = 1"]
    params = [administrador_id]
    if negocio_id:
        where.append("canchas.negocio_id = ?")
        params.append(int(negocio_id))
    if cancha_id:
        where.append("canchas.id = ?")
        params.append(int(cancha_id))
    canchas = conexion.execute(
        f"""
        SELECT canchas.id, canchas.nombre, canchas.precio, canchas.deporte, canchas.negocio_id,
               negocios.nombre AS negocio_nombre, negocios.hora_apertura, negocios.hora_cierre
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE {' AND '.join(where)}
        ORDER BY canchas.id ASC
        """,
        params,
    ).fetchall()
    conexion.close()

    if not canchas:
        return {"canchas": [], "horas": [], "filas": [], "fecha": fecha_iso}

    horas = []
    for c in canchas:
        apertura = c["hora_apertura"] or ""
        cierre = c["hora_cierre"] or ""
        if apertura and cierre:
            for h in HORAS_DISPONIBLES:
                if _hora_dentro(h, apertura, cierre) and h not in horas:
                    horas.append(h)
    if not horas:
        horas = list(HORAS_DISPONIBLES)
    horas.sort()

    agendas = {c["id"]: {f["hora"]: f for f in obtener_agenda_dia(c["id"], fecha_iso)} for c in canchas}
    columnas = []
    for c in canchas:
        columnas.append({
            "id": c["id"],
            "nombre": c["nombre"],
            "negocio_nombre": c["negocio_nombre"] or "",
            "deporte": c["deporte"] or "",
        })

    filas = []
    for hora in horas:
        celdas = []
        for c in canchas:
            franja = agendas.get(c["id"], {}).get(hora)
            if not franja:
                franja = {
                    "fecha": fecha_iso,
                    "hora": hora,
                    "estado": "libre",
                    "precio": int(c["precio"] or 0),
                    "reserva": None,
                    "cancelada": None,
                    "no_asistio_reserva": None,
                }
            franja = dict(franja)
            franja["cancha_id"] = c["id"]
            franja["cancha_nombre"] = c["nombre"]
            celdas.append(franja)
        filas.append({"hora": hora, "celdas": celdas})

    return {
        "canchas": columnas,
        "horas": horas,
        "filas": filas,
        "fecha": fecha_iso,
    }


def alternar_bloqueo_turno(cancha_id, fecha_iso, hora_hm, administrador_id, motivo=""):
    """Bloquea o desbloquea un turno dentro de una transacción atómica BEGIN IMMEDIATE.

    La verificación y la escritura ocurren bajo el mismo lock de escritura, por lo que dos
    operadores simultáneos no pueden dejar el turno en un estado inconsistente.
    """
    if hora_hm not in HORAS_DISPONIBLES:
        return False, "Hora no válida."

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        cancha = cursor.execute(
            "SELECT id FROM canchas WHERE id = ? AND administrador_id = ?",
            (cancha_id, administrador_id),
        ).fetchone()
        if not cancha:
            conexion.rollback()
            return False, "No puedes modificar esta cancha."

        existente = cursor.execute(
            "SELECT id, bloqueado FROM horarios WHERE cancha_id = ? AND fecha = ? AND hora = ?",
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()

        if existente and existente["bloqueado"]:
            cursor.execute("UPDATE horarios SET bloqueado = 0, motivo_bloqueo = '' WHERE id = ?", (existente["id"],))
            conexion.commit()
            return True, f"Horario {hora_hm} desbloqueado."

        # No permitir bloquear un turno que ya tiene reserva activa
        activa = cursor.execute(
            """
            SELECT id FROM reservas
            WHERE cancha_id = ? AND fecha = ? AND hora = ? AND estado IN ('confirmada', 'pendiente')
            """,
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()
        if activa:
            conexion.rollback()
            return False, "Ese turno ya tiene una reserva activa. Cancélala primero si necesitas bloquearlo."

        if existente:
            cursor.execute("UPDATE horarios SET bloqueado = 1, motivo_bloqueo = ? WHERE id = ?", (motivo or '', existente["id"]))
        else:
            cursor.execute(
                "INSERT INTO horarios (cancha_id, fecha, hora, bloqueado, motivo_bloqueo) VALUES (?, ?, ?, 1, ?)",
                (cancha_id, fecha_iso, hora_hm, motivo or ''),
            )
        conexion.commit()
        return True, f"Horario {hora_hm} bloqueado."
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El horario está siendo modificado por otra operación. Intenta de nuevo."
    finally:
        conexion.close()


# ---------------- RESERVAS ATÓMICAS, PAGOS Y CANCELACIONES (FASES 1 Y 2) ----------------

def crear_reserva_atomica(
    usuario_id,
    cancha_id,
    fecha_iso,
    hora_hm,
    nombre_reserva="",
    deporte_reserva="",
    modalidad_reserva="",
    origen="web",
    telefono_reserva="",
    reserva_fija_id=None,
    estado_pago="pendiente",
    monto_abonado=0,
    cliente_id=None,
    metodo_pago="Efectivo",
    registrado_por=None,
):
    """
    Crea una reserva confirmada de inmediato dentro de una transacción BEGIN IMMEDIATE.
    Impide cruces de horario incluso ante peticiones simultáneas gracias al índice único parcial.
    Si hay abono o pago total, registra el movimiento real en reserva_pagos con su método.
    Devuelve (ok: bool, mensaje_o_error: str, reserva_id: int | None, precio_aplicado: int).
    """
    if hora_hm not in HORAS_DISPONIBLES:
        return False, "La hora seleccionada no es válida.", None, 0

    if estado_pago not in ESTADOS_PAGO:
        estado_pago = "pendiente"

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()

        cancha = cursor.execute(
            "SELECT id, nombre, precio, deporte, tipo_futbol, administrador_id, negocio_id FROM canchas WHERE id = ?",
            (cancha_id,),
        ).fetchone()
        if not cancha:
            conexion.rollback()
            return False, "La cancha seleccionada no existe.", None, 0

        # No se permite agendar fuera del horario maestro del negocio [hora_apertura, hora_cierre]
        if not hora_dentro_horario_negocio(
            hora_hm, negocio_id=cancha["negocio_id"], conexion_externa=conexion
        ):
            conexion.rollback()
            return False, "Esa hora está fuera del horario de apertura del negocio.", None, 0

        # Verificar si el horario está bloqueado
        bloqueado = cursor.execute(
            "SELECT id FROM horarios WHERE cancha_id = ? AND fecha = ? AND hora = ? AND bloqueado = 1",
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()
        if bloqueado:
            conexion.rollback()
            return False, "Ese horario está bloqueado por la cancha.", None, 0

        # Verificar reserva activa previa
        ocupada = cursor.execute(
            """
            SELECT id FROM reservas
            WHERE cancha_id = ? AND fecha = ? AND hora = ? AND estado IN ('confirmada', 'pendiente')
            """,
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()
        if ocupada:
            conexion.rollback()
            return False, "Ese turno ya fue reservado. Elige otra hora.", None, 0

        precio_aplicado = calcular_precio_turno(cancha_id, fecha_iso, hora_hm, cancha["precio"], conexion)
        deporte_final = deporte_reserva or cancha["deporte"] or "Fútbol"
        modalidad_final = modalidad_reserva or cancha["tipo_futbol"]

        monto_final = 0
        if estado_pago == "pagado":
            monto_final = precio_aplicado
        elif estado_pago == "abonado":
            monto_final = max(0, min(int(monto_abonado or 0), precio_aplicado))

        telefono_final = telefono_reserva or ""
        cursor.execute(
            """
            INSERT INTO reservas (
                usuario_id, cancha_id, fecha, hora, estado,
                nombre_reserva, deporte_reserva, modalidad_reserva,
                origen, estado_pago, monto_abonado, precio_aplicado,
                telefono_reserva, reserva_fija_id, cliente_id, cliente_nombre,
                cliente_telefono, metodo_pago
            )
            VALUES (?, ?, ?, ?, 'confirmada', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                usuario_id,
                cancha_id,
                fecha_iso,
                hora_hm,
                nombre_reserva,
                deporte_final,
                modalidad_final,
                origen,
                estado_pago,
                monto_final,
                precio_aplicado,
                telefono_final,
                reserva_fija_id,
                cliente_id,
                nombre_reserva,
                telefono_final,
                _metodo_pago_valido(metodo_pago) if monto_final > 0 else "",
            ),
        )
        reserva_id = cursor.lastrowid

        # Movimiento real de caja: abono inicial o pago total con su método.
        if monto_final > 0:
            cursor.execute(
                """
                INSERT INTO reserva_pagos (reserva_id, monto, metodo_pago, concepto, fecha_registro, registrado_por)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    reserva_id,
                    monto_final,
                    _metodo_pago_valido(metodo_pago),
                    "Pago total" if estado_pago == "pagado" else "Abono inicial",
                    ahora_colombia().isoformat(),
                    registrado_por or usuario_id,
                ),
            )

        conexion.commit()
        return True, "Reserva confirmada.", reserva_id, precio_aplicado
    except sqlite3.IntegrityError:
        conexion.rollback()
        return False, "Ese turno acaba de ser reservado por otra persona.", None, 0
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El horario no está disponible en este momento. Intenta de nuevo.", None, 0
    finally:
        conexion.close()


def actualizar_estado_pago(reserva_id, administrador_id, nuevo_estado, monto_abonado=None):
    """Permite al administrador cambiar el estado de pago (pendiente, abonado, pagado)."""
    if nuevo_estado not in ESTADOS_PAGO:
        return False, "Estado de pago no válido."

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    reserva = cursor.execute(
        """
        SELECT reservas.id, reservas.precio_aplicado, reservas.monto_abonado, canchas.precio AS precio_base
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        WHERE reservas.id = ? AND canchas.administrador_id = ?
        """,
        (reserva_id, administrador_id),
    ).fetchone()
    if not reserva:
        conexion.close()
        return False, "No puedes modificar una reserva que no pertenece a tus canchas."

    precio = int(reserva["precio_aplicado"] or reserva["precio_base"] or 0)
    if nuevo_estado == "pendiente":
        monto = 0
    elif nuevo_estado == "pagado":
        monto = precio
    else:
        # Abonado: usamos el monto enviado si es válido; si no, conservamos previo o 50 %
        if monto_abonado is not None and str(monto_abonado).strip().isdigit() and int(monto_abonado) > 0:
            monto = min(int(monto_abonado), precio)
        elif int(reserva["monto_abonado"] or 0) > 0 and int(reserva["monto_abonado"]) < precio:
            monto = int(reserva["monto_abonado"])
        else:
            monto = precio // 2

    cursor.execute(
        "UPDATE reservas SET estado_pago = ?, monto_abonado = ? WHERE id = ?",
        (nuevo_estado, monto, reserva_id),
    )
    conexion.commit()
    conexion.close()
    return True, "Estado de pago actualizado."


def registrar_pago_reserva(reserva_id, administrador_id, monto, metodo_pago="Efectivo", concepto="", registrado_por=None):
    """Registra un movimiento real en reserva_pagos y recalcula el estado de pago.

    administrador_id es el dueño del negocio (para empleados se resuelve en la ruta).
    Devuelve (ok, mensaje, datos) con total_pagado y saldo_pendiente.
    """
    try:
        monto = int(monto)
    except (TypeError, ValueError):
        return False, "El monto del pago no es válido.", {}
    if monto <= 0:
        return False, "El monto del pago debe ser mayor a cero.", {}
    if metodo_pago not in METODOS_PAGO:
        return False, "Selecciona un método de pago válido (Efectivo, Nequi, Daviplata o Transferencia).", {}

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        reserva = cursor.execute(
            """
            SELECT reservas.id, reservas.estado, reservas.precio_aplicado, canchas.precio AS precio_base
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE reservas.id = ? AND canchas.administrador_id = ?
            """,
            (reserva_id, administrador_id),
        ).fetchone()
        if not reserva:
            conexion.rollback()
            return False, "No puedes modificar una reserva que no pertenece a tus canchas.", {}
        if reserva["estado"] not in ("confirmada", "pendiente"):
            conexion.rollback()
            return False, "Esta reserva ya no está activa; no se pueden registrar pagos.", {}

        precio = int(reserva["precio_aplicado"] or reserva["precio_base"] or 0)
        pagado_previo = int(
            cursor.execute(
                "SELECT COALESCE(SUM(monto), 0) AS total FROM reserva_pagos WHERE reserva_id = ?",
                (reserva_id,),
            ).fetchone()["total"]
            or 0
        )
        saldo = max(0, precio - pagado_previo)
        if saldo <= 0:
            conexion.rollback()
            return False, "Esta reserva ya está pagada por completo.", {}
        if monto > saldo:
            conexion.rollback()
            return False, f"El monto supera el saldo pendiente (${saldo:,}).".replace(",", "."), {}

        nuevo_total = pagado_previo + monto
        if nuevo_total >= precio:
            nuevo_estado = "pagado"
            monto_abonado = precio
            concepto_final = concepto or "Saldo final"
        else:
            nuevo_estado = "abonado"
            monto_abonado = nuevo_total
            concepto_final = concepto or ("Abono inicial" if pagado_previo == 0 else "Abono")

        cursor.execute(
            """
            INSERT INTO reserva_pagos (reserva_id, monto, metodo_pago, concepto, fecha_registro, registrado_por)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                reserva_id,
                monto,
                metodo_pago,
                concepto_final[:120],
                ahora_colombia().isoformat(),
                registrado_por,
            ),
        )
        cursor.execute(
            "UPDATE reservas SET estado_pago = ?, monto_abonado = ?, metodo_pago = ? WHERE id = ?",
            (nuevo_estado, monto_abonado, metodo_pago, reserva_id),
        )
        conexion.commit()
        return True, "Pago registrado correctamente.", {
            "total_pagado": nuevo_total,
            "saldo_pendiente": max(0, precio - nuevo_total),
            "estado_pago": nuevo_estado,
        }
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El pago no se pudo registrar por concurrencia. Intenta de nuevo.", {}
    finally:
        conexion.close()


def marcar_no_asistio(reserva_id, actor_rol, actor_id):
    """Marca una reserva como 'no_asistio', libera el horario y suma una falla al cliente.

    Funciona para el dueño y para un empleado del mismo negocio. No borra al cliente.
    """
    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        reserva = cursor.execute(
            """
            SELECT reservas.*, canchas.administrador_id AS administrador_id,
                   canchas.negocio_id AS negocio_id, canchas.nombre AS cancha_nombre,
                   negocios.nombre AS negocio_nombre,
                   usuarios.nombre AS nombre_usuario, usuarios.telefono AS telefono_usuario
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            LEFT JOIN negocios ON canchas.negocio_id = negocios.id
            JOIN usuarios ON reservas.usuario_id = usuarios.id
            WHERE reservas.id = ?
            """,
            (reserva_id,),
        ).fetchone()
        if not reserva:
            conexion.rollback()
            return False, "La reserva no existe.", {}

        if actor_rol == "administrador":
            if reserva["administrador_id"] != actor_id:
                conexion.rollback()
                return False, "No puedes modificar reservas de una cancha que no te pertenece.", {}
        elif actor_rol == "empleado":
            empleado = cursor.execute(
                "SELECT negocio_id FROM usuarios WHERE id = ? AND tipo_usuario = 'empleado'",
                (actor_id,),
            ).fetchone()
            if not empleado or empleado["negocio_id"] != reserva["negocio_id"]:
                conexion.rollback()
                return False, "No puedes modificar reservas de un negocio que no te corresponde.", {}
        else:
            conexion.rollback()
            return False, "Acción no autorizada.", {}

        if reserva["estado"] not in ("confirmada", "pendiente"):
            conexion.rollback()
            return False, "Esta reserva ya no está activa.", {}

        ahora_iso = ahora_colombia().isoformat()
        cursor.execute(
            """
            UPDATE reservas
            SET estado = 'no_asistio',
                cancelada_por_rol = ?,
                cancelada_por_id = ?,
                cancelada_en = ?,
                motivo_cancelacion = 'No asistió'
            WHERE id = ?
            """,
            (actor_rol, actor_id, ahora_iso, reserva_id),
        )

        if reserva["reserva_fija_id"]:
            cursor.execute(
                """
                INSERT OR IGNORE INTO reservas_fijas_excepciones (reserva_fija_id, fecha, motivo, creada_en)
                VALUES (?, ?, 'No asistió', ?)
                """,
                (reserva["reserva_fija_id"], reserva["fecha"], ahora_iso),
            )

        negocio_id = reserva["negocio_id"]
        cliente_id = None
        inasistencias = 0
        if negocio_id:
            nombre = (reserva["cliente_nombre"] or reserva["nombre_reserva"] or reserva["nombre_usuario"] or "Cliente").strip()
            telefono = reserva["cliente_telefono"] or reserva["telefono_reserva"] or reserva["telefono_usuario"] or ""
            tel_dig = _solo_digitos(telefono)
            cliente = cursor.execute(
                """
                SELECT id, inasistencias FROM clientes_negocio
                WHERE negocio_id = ?
                  AND (
                        (? IS NOT NULL AND usuario_id = ?)
                        OR (? != '' AND REPLACE(REPLACE(REPLACE(telefono,' ',''),'+',''),'-','') = ?)
                        OR (lower(trim(nombre)) = lower(trim(?)))
                  )
                ORDER BY CASE
                    WHEN ? IS NOT NULL AND usuario_id = ? THEN 0
                    WHEN ? != '' AND REPLACE(REPLACE(REPLACE(telefono,' ',''),'+',''),'-','') = ? THEN 1
                    ELSE 2 END, id ASC
                LIMIT 1
                """,
                (
                    negocio_id,
                    reserva["usuario_id"], reserva["usuario_id"],
                    tel_dig, tel_dig,
                    nombre,
                    reserva["usuario_id"], reserva["usuario_id"],
                    tel_dig, tel_dig,
                ),
            ).fetchone()
            if cliente:
                cliente_id = cliente["id"]
                inasistencias = int(cliente["inasistencias"] or 0) + 1
                cursor.execute(
                    "UPDATE clientes_negocio SET inasistencias = ?, red_flag = 1 WHERE id = ?",
                    (inasistencias, cliente_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO clientes_negocio
                        (negocio_id, nombre, telefono, notas, usuario_id, horas_acumuladas,
                         premios_reclamados, fecha_creacion, inasistencias, red_flag)
                    VALUES (?, ?, ?, '', ?, 0, 0, ?, 1, 1)
                    """,
                    (negocio_id, nombre, telefono, reserva["usuario_id"], ahora_iso),
                )
                cliente_id = cursor.lastrowid
                inasistencias = 1

        conexion.commit()
        return True, "Reserva marcada como 'No asistió'. El horario quedó libre.", {
            "cliente_id": cliente_id,
            "inasistencias": inasistencias,
            "negocio_id": negocio_id,
        }
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "No se pudo liberar el horario por concurrencia. Intenta de nuevo.", {}
    finally:
        conexion.close()


def perdonar_red_flag(cliente_id, administrador_id):
    """Quita la alerta roja de un cliente del negocio (conserva el historial de fallas)."""
    conexion = obtener_conexion()
    try:
        fila = conexion.execute(
            """
            SELECT clientes_negocio.id, clientes_negocio.inasistencias
            FROM clientes_negocio
            JOIN negocios ON clientes_negocio.negocio_id = negocios.id
            WHERE clientes_negocio.id = ? AND negocios.administrador_id = ?
            """,
            (cliente_id, administrador_id),
        ).fetchone()
        if not fila:
            return False, "Cliente no encontrado en tus negocios.", 0
        conexion.execute("UPDATE clientes_negocio SET red_flag = 0 WHERE id = ?", (cliente_id,))
        conexion.commit()
        return True, "Alerta roja perdonada. El historial de fallas se conserva.", int(fila["inasistencias"] or 0)
    finally:
        conexion.close()


def puede_cancelar_jugador(fecha_iso, hora_hm):
    """
    Valida en zona America/Bogota si un jugador puede cancelar su reserva:
    - No puede cancelar una reserva que ya pasó.
    - Debe faltar al menos HORAS_MIN_CANCELACION (3 horas) para el inicio.
    """
    ahora = ahora_colombia()
    inicio_turno = fecha_hora_colombia(fecha_iso, hora_hm)
    if inicio_turno <= ahora:
        return False, "Esta reserva ya pasó y no se puede cancelar."

    limite = inicio_turno - timedelta(hours=HORAS_MIN_CANCELACION)
    if ahora > limite:
        return False, "Ya no puedes cancelar. Comunícate con la cancha."

    return True, ""


def cancelar_reserva(reserva_id, actor_rol, actor_id, motivo=""):
    """
    Cancela una reserva validando rol, propiedad y regla de 3 horas para jugadores.
    Registra quién canceló, cuándo y motivo, y agrega excepción si pertenece a una reserva fija.
    """
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    reserva = cursor.execute(
        """
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               canchas.administrador_id AS administrador_id,
               canchas.direccion AS direccion_cancha,
               canchas.telefono AS telefono_cancha
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE reservas.id = ?
        """,
        (reserva_id,),
    ).fetchone()

    if not reserva:
        conexion.close()
        return False, "La reserva no existe.", None

    if reserva["estado"] not in ("confirmada", "pendiente"):
        conexion.close()
        return False, "Esta reserva ya no está activa.", None

    if actor_rol == "jugador":
        if reserva["usuario_id"] != actor_id or reserva["origen"] == "admin":
            conexion.close()
            return False, "No puedes cancelar esta reserva.", None
        permitido, msg_error = puede_cancelar_jugador(reserva["fecha"], reserva["hora"])
        if not permitido:
            conexion.close()
            return False, msg_error, reserva
    elif actor_rol == "administrador":
        if reserva["administrador_id"] != actor_id:
            conexion.close()
            return False, "No puedes cancelar reservas de una cancha que no te pertenece.", None
    elif actor_rol == "empleado":
        empleado = cursor.execute(
            "SELECT negocio_id FROM usuarios WHERE id = ? AND tipo_usuario = 'empleado'",
            (actor_id,),
        ).fetchone()
        negocio_reserva = cursor.execute(
            "SELECT negocio_id FROM canchas WHERE id = ?", (reserva["cancha_id"],)
        ).fetchone()
        if (
            not empleado
            or not negocio_reserva
            or empleado["negocio_id"] != negocio_reserva["negocio_id"]
        ):
            conexion.close()
            return False, "No puedes cancelar reservas de un negocio que no te corresponde.", None
    else:
        conexion.close()
        return False, "Acción no autorizada.", None

    # Regla de protección de caja: un empleado NO puede eliminar reservas con dinero registrado.
    if actor_rol == "empleado":
        movimientos = cursor.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(monto), 0) AS total FROM reserva_pagos WHERE reserva_id = ?",
            (reserva_id,),
        ).fetchone()
        if (
            (movimientos and movimientos["n"] > 0 and int(movimientos["total"] or 0) > 0)
            or int(reserva["monto_abonado"] or 0) > 0
            or (reserva["estado_pago"] or "") == "pagado"
        ):
            conexion.close()
            return False, (
                "Esta reserva ya tiene pagos o abonos registrados. "
                "Un empleado no puede eliminarla; pide autorización al dueño del negocio."
            ), reserva

    ahora_iso = ahora_colombia().isoformat()
    motivo_limpio = (motivo or "").strip()[:200]

    cursor.execute(
        """
        UPDATE reservas
        SET estado = 'cancelada',
            cancelada_por_rol = ?,
            cancelada_por_id = ?,
            cancelada_en = ?,
            motivo_cancelacion = ?
        WHERE id = ?
        """,
        (actor_rol, actor_id, ahora_iso, motivo_limpio, reserva_id),
    )

    # Si pertenece a una reserva fija, registramos la excepción para que no se regenere esa fecha
    if reserva["reserva_fija_id"]:
        cursor.execute(
            """
            INSERT OR IGNORE INTO reservas_fijas_excepciones (reserva_fija_id, fecha, motivo, creada_en)
            VALUES (?, ?, ?, ?)
            """,
            (reserva["reserva_fija_id"], reserva["fecha"], motivo_limpio, ahora_iso),
        )

    conexion.commit()
    conexion.close()
    return True, "Reserva cancelada correctamente.", reserva


def obtener_reservas_por_usuario(usuario_id):
    """Devuelve las reservas propias de un jugador (excluye agendadas manualmente por admin)."""
    conexion = obtener_conexion()
    reservas = conexion.execute(
        """
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               canchas.direccion AS direccion_cancha,
               canchas.telefono AS telefono_cancha,
               canchas.precio AS precio_cancha,
               canchas.tipo_futbol AS tipo_futbol,
               canchas.deporte AS deporte_cancha,
               calificaciones_cancha.id AS calificacion_id,
               calificaciones_cancha.estrellas AS calificacion_estrellas,
               calificaciones_cancha.comentario AS calificacion_comentario
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        LEFT JOIN calificaciones_cancha ON calificaciones_cancha.reserva_id = reservas.id
        WHERE reservas.usuario_id = ? AND reservas.origen != 'admin'
        ORDER BY reservas.fecha DESC, reservas.hora DESC, reservas.id DESC
        """,
        (usuario_id,),
    ).fetchall()
    conexion.close()
    return reservas


def obtener_fotos_cancha(cancha_id):
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT id, cancha_id, ruta_foto, orden, creado_en FROM cancha_fotos WHERE cancha_id = ? ORDER BY orden ASC, id ASC",
        (cancha_id,),
    ).fetchall()
    conexion.close()
    return [dict(f) for f in filas]


def agregar_foto_cancha(cancha_id, ruta_foto, orden=None):
    conexion = obtener_conexion()
    try:
        if orden is None:
            f = conexion.execute("SELECT COALESCE(MAX(orden), -1) + 1 AS n FROM cancha_fotos WHERE cancha_id = ?", (cancha_id,)).fetchone()
            orden = f["n"] if f else 0
        cursor = conexion.cursor()
        cursor.execute(
            "INSERT INTO cancha_fotos (cancha_id, ruta_foto, orden, creado_en) VALUES (?, ?, ?, ?)",
            (cancha_id, ruta_foto, orden, ahora_colombia().isoformat()),
        )
        conexion.commit()
        return cursor.lastrowid
    finally:
        conexion.close()


def eliminar_foto_cancha(foto_id, administrador_id=None):
    conexion = obtener_conexion()
    try:
        if administrador_id is not None:
            ok = conexion.execute(
                "SELECT cancha_fotos.id FROM cancha_fotos JOIN canchas ON cancha_fotos.cancha_id=canchas.id WHERE cancha_fotos.id=? AND canchas.administrador_id=?",
                (foto_id, administrador_id),
            ).fetchone()
            if not ok:
                return False
        conexion.execute("DELETE FROM cancha_fotos WHERE id = ?", (foto_id,))
        conexion.commit()
        return True
    finally:
        conexion.close()


def obtener_canchas_activas_sistema():
    """Canchas activas para seleccionar al publicar un partido (sistema Ready Match)."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT canchas.id, canchas.nombre, canchas.direccion,
               canchas.deporte, canchas.tipo_futbol, canchas.precio,
               negocios.nombre AS negocio_nombre,
               CASE
                   WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre))
                   THEN canchas.nombre
                   ELSE negocios.nombre || ' · ' || canchas.nombre
               END AS nombre_completo
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE COALESCE(canchas.activa, 1) = 1
        ORDER BY negocios.nombre ASC, canchas.nombre ASC
        """
    ).fetchall()
    conexion.close()
    return filas
