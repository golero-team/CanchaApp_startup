"""Acceso y reglas de canchas: catalogo."""

from datetime import timedelta
from CanchaApp.config import (
    HORAS_POR_DEFECTO,
    ahora_colombia,
    hoy_colombia,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.reservas import formatear_resumen_calificacion, obtener_resumen_calificaciones_cancha
from .utilidades import _valor
from .tarifas import guardar_deportes_cancha, obtener_deportes_de_cancha, obtener_precio_minimo_cancha
from .agenda import obtener_agenda_dia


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
               negocios.color AS negocio_color, negocios.latitud AS negocio_latitud,
               negocios.longitud AS negocio_longitud, negocios.ciudad AS negocio_ciudad,
               negocios.maps_url AS negocio_maps_url
        FROM canchas
        JOIN usuarios ON canchas.administrador_id = usuarios.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE COALESCE(canchas.activa, 1) = 1
          AND COALESCE(negocios.activo, 1) = 1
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
        parametros.extend([fecha, fecha, len(HORAS_POR_DEFECTO)])

    consulta += " ORDER BY canchas.id DESC"
    canchas = conexion.execute(consulta, parametros).fetchall()
    conexion.close()
    return canchas


def contar_horarios_disponibles_hoy(cancha_id):
    """Cuenta cuántos turnos libres quedan hoy (hora Colombia) en la agenda unificada."""
    hoy_iso = hoy_colombia().isoformat()
    franjas = obtener_agenda_dia(cancha_id, hoy_iso)
    return sum(1 for f in franjas if f["disponible_jugador"])


def enriquecer_cancha(cancha, fecha_hoy, favoritos_ids, deporte_contexto=None, *, _datos=None):
    """Prepara los datos listos para presentar una cancha (precio desde, disponibilidad real)."""
    deporte_principal = cancha["deporte"] if cancha["deporte"] else "Fútbol"
    deportes_ofrecidos = (list(_datos["deportes"]) if _datos is not None
                         else obtener_deportes_de_cancha(cancha["id"], deporte_principal))
    if deporte_principal not in deportes_ofrecidos:
        deportes_ofrecidos.insert(0, deporte_principal)

    if deporte_contexto and deporte_contexto in deportes_ofrecidos and deporte_contexto != deporte_principal:
        deporte_visible = deporte_contexto
        modalidad_visible = "Multideporte"
    else:
        deporte_visible = deporte_principal
        modalidad_visible = cancha["tipo_futbol"]

    if _datos is not None:
        tiene_tarifas = bool(_datos["tarifas"])
        precio_desde = min([int(cancha["precio"]), *_datos["tarifas"]])
        disponibles_hoy = _datos["disponibles"]
    else:
        precio_desde, tiene_tarifas = obtener_precio_minimo_cancha(cancha["id"], cancha["precio"])
        disponibles_hoy = contar_horarios_disponibles_hoy(cancha["id"])
    # Si ya pasó el último turno de hoy, mostramos los turnos libres de mañana
    etiqueta_disp = f"{disponibles_hoy} hoy"
    if _datos is not None:
        etiqueta_disp = _datos["etiqueta"]
    elif disponibles_hoy == 0:
        manana_iso = (hoy_colombia() + timedelta(days=1)).isoformat()
        disp_manana = sum(1 for f in obtener_agenda_dia(cancha["id"], manana_iso) if f["disponible_jugador"])
        disponibles_hoy = disp_manana
        etiqueta_disp = f"{disp_manana} mañana" if disp_manana > 0 else "Sin turnos"

    negocio_nombre = _valor(cancha, "negocio_nombre")
    nombre_cancha = cancha["nombre"]
    mismo_nombre = negocio_nombre.strip().lower() == nombre_cancha.strip().lower()
    nombre_completo = nombre_cancha if (not negocio_nombre or mismo_nombre) else f"{negocio_nombre} · {nombre_cancha}"
    calificacion = formatear_resumen_calificacion(
        _datos["calificacion"] if _datos is not None else obtener_resumen_calificaciones_cancha(cancha["id"])
    )

    return {
        "id": cancha["id"],
        "nombre": nombre_completo,
        "nombre_cancha": nombre_cancha,
        "negocio_id": _valor(cancha, "negocio_id", None),
        "negocio_nombre": negocio_nombre,
        "negocio_logo": _valor(cancha, "negocio_logo"),
        "negocio_color": _valor(cancha, "negocio_color", "#0066EE"),
        "negocio_latitud": _valor(cancha, "negocio_latitud", None),
        "negocio_longitud": _valor(cancha, "negocio_longitud", None),
        "negocio_ciudad": _valor(cancha, "negocio_ciudad", ""),
        "negocio_maps_url": _valor(cancha, "negocio_maps_url", ""),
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
        "fotos": _datos["fotos"] if _datos is not None else obtener_fotos_cancha(cancha["id"]),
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
               COALESCE(negocios.activo, 1) AS negocio_activo,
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
    """Canchas activas para seleccionar al publicar un partido (sistema Golero)."""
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
        WHERE COALESCE(canchas.activa, 1) = 1 AND COALESCE(negocios.activo, 1) = 1
        ORDER BY negocios.nombre ASC, canchas.nombre ASC
        """
    ).fetchall()
    conexion.close()
    return filas


def cargar_catalogo(ids, fechas):
    if not ids:
        return {}
    marcas = ",".join("?" for _ in ids)
    c = obtener_conexion()
    try:
        datos = {id_: {"deportes": [], "fotos": [], "tarifas": [], "ocupados": set(),
                       "bloqueados": set(), "calificacion": {"total": 0, "promedio": None}}
                 for id_ in ids}
        for fila in c.execute(f"SELECT cancha_id,deporte FROM cancha_deportes WHERE cancha_id IN ({marcas}) ORDER BY id", ids):
            datos[fila["cancha_id"]]["deportes"].append(fila["deporte"])
        for fila in c.execute(f"SELECT * FROM cancha_fotos WHERE cancha_id IN ({marcas}) ORDER BY orden,id", ids):
            datos[fila["cancha_id"]]["fotos"].append(dict(fila))
        for fila in c.execute(f"SELECT cancha_id,precio FROM tarifas_cancha WHERE cancha_id IN ({marcas})", ids):
            datos[fila["cancha_id"]]["tarifas"].append(int(fila["precio"]))
        for fila in c.execute(f"SELECT cancha_id,COUNT(*) AS total,AVG(estrellas) AS promedio "
                             f"FROM calificaciones_cancha WHERE cancha_id IN ({marcas}) GROUP BY cancha_id", ids):
            datos[fila["cancha_id"]]["calificacion"] = dict(fila)
        for tabla, destino, condicion in (("reservas", "ocupados", "estado IN ('confirmada','pendiente')"),
                                          ("horarios", "bloqueados", "bloqueado=1")):
            for fila in c.execute(
                f"SELECT cancha_id,fecha,hora FROM {tabla} WHERE cancha_id IN ({marcas}) "
                f"AND fecha IN (?,?) AND {condicion}", [*ids, *fechas],
            ):
                datos[fila["cancha_id"]][destino].add((fila["fecha"], fila["hora"]))
        for fila in c.execute(
            f"SELECT c.id,n.hora_apertura,n.hora_cierre FROM canchas c "
            f"LEFT JOIN negocios n ON n.id=c.negocio_id WHERE c.id IN ({marcas})", ids,
        ):
            datos[fila["id"]]["horario"] = (fila["hora_apertura"], fila["hora_cierre"])
        return datos
    finally:
        c.close()
