"""Operaciones de base de datos para equipos, integrantes, partidos, solicitudes y notificaciones."""

from datetime import datetime

from CanchaApp.db.connection import obtener_conexion
from CanchaApp.horas import turno_dentro_horario


# ---------------- EQUIPOS E INTEGRANTES ----------------

def existe_equipo_por_nombre(nombre, excluir_id=None):
    """Comprueba si ya existe un equipo con ese nombre (opcionalmente excluyendo un ID)."""
    conexion = obtener_conexion()
    if excluir_id:
        fila = conexion.execute(
            "SELECT id FROM equipos WHERE LOWER(nombre) = LOWER(?) AND id != ?",
            (nombre, excluir_id),
        ).fetchone()
    else:
        fila = conexion.execute(
            "SELECT id FROM equipos WHERE LOWER(nombre) = LOWER(?)",
            (nombre,),
        ).fetchone()
    conexion.close()
    return fila is not None


def actualizar_equipo(equipo_id, capitan_id, nombre, categoria, tipo_futbol, descripcion, deporte):
    """Actualiza un equipo solo si pertenece al capitán indicado."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        UPDATE equipos
        SET nombre = ?, categoria = ?, tipo_futbol = ?, descripcion = ?, deporte = ?
        WHERE id = ? AND capitan_id = ?
        """,
        (nombre, categoria, tipo_futbol, descripcion, deporte, equipo_id, capitan_id),
    )
    actualizados = cursor.rowcount
    conexion.commit()
    conexion.close()
    return actualizados > 0


def crear_equipo(nombre, categoria, tipo_futbol, capitan_id, descripcion, deporte="Fútbol"):
    """Registra un nuevo equipo y devuelve su ID."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        INSERT INTO equipos (nombre, categoria, tipo_futbol, capitan_id, descripcion, deporte)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (nombre, categoria, tipo_futbol, capitan_id, descripcion, deporte),
    )
    equipo_id = cursor.lastrowid
    conexion.commit()
    conexion.close()
    return equipo_id


def obtener_equipos_por_capitan(capitan_id):
    """Devuelve los equipos donde el usuario es capitán."""
    conexion = obtener_conexion()
    equipos = conexion.execute(
        "SELECT * FROM equipos WHERE capitan_id = ? ORDER BY id DESC",
        (capitan_id,),
    ).fetchall()
    conexion.close()
    return equipos


def obtener_equipo_por_id(equipo_id):
    """Busca un equipo específico por su ID."""
    conexion = obtener_conexion()
    equipo = conexion.execute(
        "SELECT * FROM equipos WHERE id = ?",
        (equipo_id,),
    ).fetchone()
    conexion.close()
    return equipo


def agregar_integrante_equipo(equipo_id, nombre_integrante, posicion=""):
    """Agrega un integrante a un equipo."""
    conexion = obtener_conexion()
    conexion.execute(
        """
        INSERT INTO equipo_integrantes (equipo_id, nombre_integrante, posicion)
        VALUES (?, ?, ?)
        """,
        (equipo_id, nombre_integrante, posicion),
    )
    conexion.commit()
    conexion.close()


def obtener_integrantes_equipo(equipo_id):
    """Lista los integrantes registrados en un equipo."""
    conexion = obtener_conexion()
    integrantes = conexion.execute(
        "SELECT * FROM equipo_integrantes WHERE equipo_id = ? ORDER BY id ASC",
        (equipo_id,),
    ).fetchall()
    conexion.close()
    return integrantes


def eliminar_integrante_equipo(integrante_id, capitan_id):
    """Elimina un integrante verificando que el equipo pertenezca al capitán."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    if not cursor.execute(
        """
        SELECT equipo_integrantes.id
        FROM equipo_integrantes
        JOIN equipos ON equipo_integrantes.equipo_id = equipos.id
        WHERE equipo_integrantes.id = ? AND equipos.capitan_id = ?
        """,
        (integrante_id, capitan_id),
    ).fetchone():
        conexion.close()
        return False

    cursor.execute("DELETE FROM equipo_integrantes WHERE id = ?", (integrante_id,))
    conexion.commit()
    conexion.close()
    return True


# ---------------- PARTIDOS Y SOLICITUDES DE RIVAL ----------------

def crear_partido(equipo_id, fecha, hora, lugar, descripcion, nivel="Intermedio", deporte="Fútbol", cancha_id=None):
    """Publica un partido en busca de rival."""
    conexion = obtener_conexion()
    conexion.execute(
        """
        INSERT INTO partidos (equipo_id, fecha, hora, lugar, descripcion, nivel, deporte, cancha_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (equipo_id, fecha, hora, lugar, descripcion, nivel, deporte, cancha_id),
    )
    conexion.commit()
    conexion.close()


import re


def _normalizar_hora_busqueda(texto):
    """Convierte una búsqueda de hora (12h AM/PM o 24h) a HH:MM 24h, o None."""
    if not texto:
        return None
    t = " ".join(str(texto).strip().lower().replace(".", "").split())
    # 24h: 20:00, 08:00
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", t)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    # 12h: 8:00 pm, 8 pm, 8:00pm
    m = re.fullmatch(r"(1[0-2]|0?\d)(?::([0-5]\d))?\s*([ap])\s*m?", t)
    if m:
        hora = int(m.group(1))
        minuto = m.group(2) or "00"
        ampm = m.group(3)
        if hora == 12:
            hora = 0
        if ampm == "p":
            hora += 12
        if 0 <= hora <= 23:
            return f"{hora:02d}:{minuto}"
    return None


def obtener_todos_los_partidos(
    tipo_futbol=None,
    categoria=None,
    deporte=None,
    nivel=None,
    fecha=None,
    busqueda=None,
):
    """Consulta partidos publicados aplicando filtros reales combinables."""
    conexion = obtener_conexion()
    consulta = """
        SELECT partidos.*,
               equipos.nombre AS nombre_equipo,
               equipos.categoria AS categoria,
               equipos.tipo_futbol AS tipo_futbol,
               equipos.capitan_id AS capitan_id,
               equipos.deporte AS deporte_equipo,
               usuarios.nombre AS nombre_capitan,
               canchas.nombre AS nombre_cancha_sistema,
               negocios.nombre AS nombre_negocio_cancha
        FROM partidos
        JOIN equipos ON partidos.equipo_id = equipos.id
        JOIN usuarios ON equipos.capitan_id = usuarios.id
        LEFT JOIN canchas ON partidos.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE 1 = 1
    """
    parametros = []

    if deporte:
        consulta += " AND partidos.deporte = ?"
        parametros.append(deporte)
    if tipo_futbol:
        consulta += " AND equipos.tipo_futbol = ?"
        parametros.append(tipo_futbol)
    if categoria:
        consulta += " AND equipos.categoria = ?"
        parametros.append(categoria)
    if nivel:
        consulta += " AND partidos.nivel = ?"
        parametros.append(nivel)
    if fecha:
        consulta += " AND partidos.fecha = ?"
        parametros.append(fecha)
    if busqueda:
        patron = f"%{busqueda.lower()}%"
        hora_busqueda = _normalizar_hora_busqueda(busqueda)
        condiciones = [
            "LOWER(partidos.lugar) LIKE ?",
            "LOWER(equipos.nombre) LIKE ?",
            "LOWER(usuarios.nombre) LIKE ?",
            "LOWER(COALESCE(canchas.nombre, '')) LIKE ?",
            "LOWER(COALESCE(negocios.nombre, '')) LIKE ?",
            """EXISTS (
                SELECT 1
                FROM solicitudes s
                JOIN equipos eq2 ON s.equipo_id = eq2.id
                WHERE s.partido_id = partidos.id
                  AND LOWER(eq2.nombre) LIKE ?
            )""",
        ]
        parametros.extend([patron, patron, patron, patron, patron, patron])
        if hora_busqueda:
            condiciones.append("partidos.hora = ?")
            parametros.append(hora_busqueda)
        consulta += " AND (" + " OR ".join(condiciones) + ")"

    consulta += " ORDER BY partidos.fecha ASC, partidos.hora ASC, partidos.id DESC"
    partidos = conexion.execute(consulta, parametros).fetchall()
    conexion.close()
    return partidos


def obtener_partido_por_id(partido_id):
    """Obtiene una publicación de partido con su equipo y capitán."""
    conexion = obtener_conexion()
    partido = conexion.execute(
        """
        SELECT partidos.*,
               equipos.nombre AS nombre_equipo,
               equipos.capitan_id AS capitan_id
        FROM partidos
        JOIN equipos ON partidos.equipo_id = equipos.id
        WHERE partidos.id = ?
        """,
        (partido_id,),
    ).fetchone()
    conexion.close()
    return partido


def existe_solicitud(partido_id, equipo_id):
    """Comprueba si ese equipo ya envió solicitud a ese partido."""
    conexion = obtener_conexion()
    fila = conexion.execute(
        "SELECT id FROM solicitudes WHERE partido_id = ? AND equipo_id = ?",
        (partido_id, equipo_id),
    ).fetchone()
    conexion.close()
    return fila is not None


def obtener_rival_aceptado(partido_id):
    """Devuelve el nombre del equipo rival aceptado para un partido, o None."""
    conexion = obtener_conexion()
    fila = conexion.execute(
        """
        SELECT equipos.nombre AS nombre_rival
        FROM solicitudes
        JOIN equipos ON solicitudes.equipo_id = equipos.id
        WHERE solicitudes.partido_id = ? AND solicitudes.estado = 'aceptada'
        """,
        (partido_id,),
    ).fetchone()
    conexion.close()
    return fila["nombre_rival"] if fila else None


def crear_solicitud(partido_id, equipo_id):
    """Registra una solicitud para jugar un partido en estado 'pendiente'."""
    conexion = obtener_conexion()
    conexion.execute(
        "INSERT INTO solicitudes (partido_id, equipo_id, estado) VALUES (?, ?, 'pendiente')",
        (partido_id, equipo_id),
    )
    conexion.commit()
    conexion.close()


def obtener_solicitudes_recibidas(capitan_id):
    """Devuelve solicitudes que otros equipos enviaron a los partidos de este capitán."""
    conexion = obtener_conexion()
    solicitudes = conexion.execute(
        """
        SELECT solicitudes.*,
               partidos.fecha AS fecha,
               partidos.hora AS hora,
               partidos.lugar AS lugar,
               partidos.deporte AS deporte,
               equipo_publicador.nombre AS mi_equipo,
               equipo_retador.nombre AS equipo_retador,
               equipo_retador.categoria AS categoria_retador,
               equipo_retador.tipo_futbol AS tipo_retador,
               usuario_retador.nombre AS capitan_retador
        FROM solicitudes
        JOIN partidos ON solicitudes.partido_id = partidos.id
        JOIN equipos AS equipo_publicador ON partidos.equipo_id = equipo_publicador.id
        JOIN equipos AS equipo_retador ON solicitudes.equipo_id = equipo_retador.id
        JOIN usuarios AS usuario_retador ON equipo_retador.capitan_id = usuario_retador.id
        WHERE equipo_publicador.capitan_id = ?
        ORDER BY
            CASE solicitudes.estado
                WHEN 'pendiente' THEN 1
                WHEN 'aceptada' THEN 2
                ELSE 3
            END,
            partidos.fecha ASC,
            partidos.hora ASC
        """,
        (capitan_id,),
    ).fetchall()
    conexion.close()
    return solicitudes


def obtener_solicitudes_enviadas(capitan_id):
    """Devuelve solicitudes enviadas por los equipos de este capitán."""
    conexion = obtener_conexion()
    solicitudes = conexion.execute(
        """
        SELECT solicitudes.*,
               partidos.fecha AS fecha,
               partidos.hora AS hora,
               partidos.lugar AS lugar,
               partidos.deporte AS deporte,
               equipo_publicador.nombre AS equipo_publicador,
               equipo_retador.nombre AS mi_equipo
        FROM solicitudes
        JOIN partidos ON solicitudes.partido_id = partidos.id
        JOIN equipos AS equipo_publicador ON partidos.equipo_id = equipo_publicador.id
        JOIN equipos AS equipo_retador ON solicitudes.equipo_id = equipo_retador.id
        WHERE equipo_retador.capitan_id = ?
        ORDER BY solicitudes.id DESC
        """,
        (capitan_id,),
    ).fetchall()
    conexion.close()
    return solicitudes


def obtener_solicitud_por_id(solicitud_id):
    """Busca una solicitud junto con ambos capitanes y los datos del partido."""
    conexion = obtener_conexion()
    solicitud = conexion.execute(
        """
        SELECT solicitudes.*,
               equipo_publicador.capitan_id AS capitan_publicador_id,
               equipo_publicador.nombre AS nombre_publicador,
               equipo_retador.capitan_id AS capitan_retador_id,
               equipo_retador.nombre AS nombre_retador,
               partidos.fecha AS fecha,
               partidos.hora AS hora,
               partidos.lugar AS lugar
        FROM solicitudes
        JOIN partidos ON solicitudes.partido_id = partidos.id
        JOIN equipos AS equipo_publicador ON partidos.equipo_id = equipo_publicador.id
        JOIN equipos AS equipo_retador ON solicitudes.equipo_id = equipo_retador.id
        WHERE solicitudes.id = ?
        """,
        (solicitud_id,),
    ).fetchone()
    conexion.close()
    return solicitud


def actualizar_estado_solicitud(solicitud_id, nuevo_estado):
    """Cambia el estado de una solicitud ('aceptada' o 'rechazada')."""
    conexion = obtener_conexion()
    conexion.execute(
        "UPDATE solicitudes SET estado = ? WHERE id = ?",
        (nuevo_estado, solicitud_id),
    )
    conexion.commit()
    conexion.close()


def _tiene_conflicto_partido_conexion(conexion, usuario_id, equipo_id, fecha, hora, excluir_partido_id=None):
    params = [fecha, hora, usuario_id, usuario_id]
    equipo_clause = ""
    if equipo_id:
        equipo_clause = " OR ep.id = ? OR er.id = ?"
        params.extend([int(equipo_id), int(equipo_id)])
    excluir_clause = ""
    if excluir_partido_id:
        excluir_clause = " AND p.id != ?"
        params.append(int(excluir_partido_id))
    fila = conexion.execute(
        f"""
        SELECT p.id
        FROM partidos p
        JOIN equipos ep ON p.equipo_id = ep.id
        JOIN solicitudes s ON s.partido_id = p.id AND s.estado = 'aceptada'
        JOIN equipos er ON s.equipo_id = er.id
        WHERE p.fecha = ? AND p.hora = ?
          AND (ep.capitan_id = ? OR er.capitan_id = ?{equipo_clause})
          {excluir_clause}
        LIMIT 1
        """,
        params,
    ).fetchone()
    return fila is not None


def tiene_conflicto_partido(usuario_id, equipo_id, fecha, hora, excluir_partido_id=None):
    conexion = obtener_conexion()
    try:
        return _tiene_conflicto_partido_conexion(conexion, usuario_id, equipo_id, fecha, hora, excluir_partido_id)
    finally:
        conexion.close()


def marcar_solicitudes_cruce_horario(conexion, usuario_ids, equipo_ids, fecha, hora, excluir_partido_id=None):
    """Marca como no_disponible_cruce las solicitudes pendientes en conflicto de horario."""
    usuario_ids = {int(u) for u in (usuario_ids or []) if u}
    equipo_ids = {int(e) for e in (equipo_ids or []) if e}
    if not usuario_ids and not equipo_ids:
        return 0

    condiciones = []
    params = [fecha, hora]
    if usuario_ids:
        marcas_u = ",".join("?" for _ in usuario_ids)
        condiciones.append(f"ep.capitan_id IN ({marcas_u})")
        condiciones.append(f"er.capitan_id IN ({marcas_u})")
        params.extend(list(usuario_ids))
        params.extend(list(usuario_ids))
    if equipo_ids:
        marcas_e = ",".join("?" for _ in equipo_ids)
        condiciones.append(f"ep.id IN ({marcas_e})")
        condiciones.append(f"er.id IN ({marcas_e})")
        params.extend(list(equipo_ids))
        params.extend(list(equipo_ids))

    excluir_clause = ""
    if excluir_partido_id:
        excluir_clause = " AND p.id != ?"
        params.append(int(excluir_partido_id))

    cursor = conexion.execute(
        f"""
        UPDATE solicitudes
        SET estado = 'no_disponible_cruce'
        WHERE estado = 'pendiente'
          AND id IN (
              SELECT s.id
              FROM solicitudes s
              JOIN partidos p ON s.partido_id = p.id
              JOIN equipos ep ON p.equipo_id = ep.id
              JOIN equipos er ON s.equipo_id = er.id
              WHERE p.fecha = ? AND p.hora = ?
                AND ({' OR '.join(condiciones)})
                {excluir_clause}
          )
        """,
        params,
    )
    return cursor.rowcount


def aceptar_solicitud_atomica(solicitud_id, capitan_publicador_id):
    """
    Acepta una solicitud de partido de forma atómica.
    - Valida pertenencia/estado.
    - Valida conflictos de horario (jugador/equipo).
    - Si el partido tiene cancha del sistema, verifica disponibilidad y crea reserva Agendada.
    - Marca otras solicitudes pendientes del mismo partido como rechazadas.
    - Marca solicitudes pendientes en cruce horario como no_disponible_cruce.
    """
    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        solicitud = conexion.execute(
            """
            SELECT s.*, p.fecha, p.hora, p.lugar, p.cancha_id, p.deporte, p.descripcion,
                   ep.capitan_id AS capitan_publicador_id, ep.nombre AS nombre_publicador,
                   er.capitan_id AS capitan_retador_id, er.nombre AS nombre_retador,
                   er.id AS equipo_retador_id
            FROM solicitudes s
            JOIN partidos p ON s.partido_id = p.id
            JOIN equipos ep ON p.equipo_id = ep.id
            JOIN equipos er ON s.equipo_id = er.id
            WHERE s.id = ?
            """,
            (solicitud_id,),
        ).fetchone()

        if not solicitud or int(solicitud["capitan_publicador_id"]) != int(capitan_publicador_id):
            conexion.rollback()
            return False, "No puedes responder esta solicitud.", None
        if solicitud["estado"] != "pendiente":
            conexion.rollback()
            return False, "Esta solicitud ya fue respondida.", None

        ya_aceptada = conexion.execute(
            "SELECT id FROM solicitudes WHERE partido_id = ? AND estado = 'aceptada' LIMIT 1",
            (solicitud["partido_id"],),
        ).fetchone()
        if ya_aceptada:
            conexion.rollback()
            return False, "Ya aceptaste otro rival para este partido.", None

        fecha = solicitud["fecha"]
        hora = solicitud["hora"]
        partido_id = solicitud["partido_id"]

        # Conflictos: capitán publicador, capitán retador, equipo publicador, equipo retador
        equipo_publicador_id = conexion.execute("SELECT equipo_id FROM partidos WHERE id = ?", (partido_id,)).fetchone()["equipo_id"]
        for uid, eid in (
            (solicitud["capitan_publicador_id"], equipo_publicador_id),
            (solicitud["capitan_retador_id"], solicitud["equipo_retador_id"]),
        ):
            if _tiene_conflicto_partido_conexion(conexion, uid, eid, fecha, hora, excluir_partido_id=partido_id):
                conexion.rollback()
                return False, "Ya tienes un partido confirmado en este horario", None

        reserva_id = None
        if solicitud["cancha_id"]:
            # Verificación atómica de disponibilidad + creación de reserva en agenda.
            cancha = conexion.execute(
                "SELECT id, nombre, precio, deporte, tipo_futbol, administrador_id, negocio_id, activa, direccion FROM canchas WHERE id = ?",
                (solicitud["cancha_id"],),
            ).fetchone()
            if not cancha or not int(cancha["activa"] if cancha["activa"] is not None else 1):
                conexion.rollback()
                return False, "Esta cancha ya no está disponible; acuerden otra hora o cancha", None

            negocio = conexion.execute(
                "SELECT hora_apertura, hora_cierre, activo FROM negocios WHERE id=?",
                (cancha["negocio_id"],),
            ).fetchone() if cancha["negocio_id"] else None
            if negocio and not int(negocio["activo"] if negocio["activo"] is not None else 1):
                conexion.rollback()
                return False, "Esta cancha ya no está disponible; acuerden otra hora o cancha", None
            if negocio and negocio["hora_apertura"] and negocio["hora_cierre"]:
                if not turno_dentro_horario(hora, negocio["hora_apertura"], negocio["hora_cierre"]):
                    conexion.rollback()
                    return False, "Esta cancha ya fue ocupada en ese horario; acuerden otra hora o cancha", None

            bloqueada = conexion.execute(
                "SELECT id FROM horarios WHERE cancha_id=? AND fecha=? AND hora=? AND bloqueado=1",
                (cancha["id"], fecha, hora),
            ).fetchone()
            ocupada = conexion.execute(
                "SELECT id FROM reservas WHERE cancha_id=? AND fecha=? AND hora=? AND estado IN ('confirmada','pendiente')",
                (cancha["id"], fecha, hora),
            ).fetchone()
            if bloqueada or ocupada:
                conexion.rollback()
                return False, "Esta cancha ya fue ocupada en ese horario; acuerden otra hora o cancha", None

            nombre_reserva = f"Partido Golero: {solicitud['nombre_publicador']} vs {solicitud['nombre_retador']}"[:120]
            precio_aplicado = conexion.execute(
                """
                SELECT precio FROM tarifas_cancha
                WHERE cancha_id=? AND ? BETWEEN hora_inicio AND hora_fin
                  AND (',' || dias_semana || ',') LIKE ?
                ORDER BY id DESC LIMIT 1
                """,
                (cancha["id"], hora, f"%,{datetime.strptime(fecha, '%Y-%m-%d').weekday()},%"),
            ).fetchone()
            precio = int(precio_aplicado["precio"]) if precio_aplicado else int(cancha["precio"] or 0)

            cursor = conexion.execute(
                """
                INSERT INTO reservas (
                    usuario_id, cancha_id, fecha, hora, estado,
                    nombre_reserva, deporte_reserva, modalidad_reserva,
                    origen, estado_pago, monto_abonado, precio_aplicado,
                    telefono_reserva, reserva_fija_id, cliente_id, cliente_nombre,
                    cliente_telefono, metodo_pago
                ) VALUES (?, ?, ?, ?, 'confirmada', ?, ?, ?, 'admin', 'pendiente', 0, ?, '', NULL, NULL, ?, '', 'Efectivo')
                """,
                (
                    solicitud["capitan_publicador_id"],
                    cancha["id"],
                    fecha,
                    hora,
                    nombre_reserva,
                    solicitud["deporte"] or cancha["deporte"] or "Fútbol",
                    cancha["tipo_futbol"] or "",
                    precio,
                    nombre_reserva,
                ),
            )
            reserva_id = cursor.lastrowid

        conexion.execute("UPDATE solicitudes SET estado='aceptada' WHERE id=?", (solicitud_id,))
        conexion.execute(
            "UPDATE solicitudes SET estado='rechazada' WHERE partido_id=? AND id!=? AND estado='pendiente'",
            (partido_id, solicitud_id),
        )

        marcar_solicitudes_cruce_horario(
            conexion,
            usuario_ids=[solicitud["capitan_publicador_id"], solicitud["capitan_retador_id"]],
            equipo_ids=[equipo_publicador_id, solicitud["equipo_retador_id"]],
            fecha=fecha,
            hora=hora,
            excluir_partido_id=partido_id,
        )

        conexion.commit()
        return True, "ok", {
            "solicitud": dict(solicitud),
            "reserva_id": reserva_id,
            "equipo_publicador_id": equipo_publicador_id,
        }
    except Exception:
        conexion.rollback()
        return False, "No se pudo aceptar la solicitud. Intenta de nuevo.", None
    finally:
        conexion.close()


# ---------------- NOTIFICACIONES Y NOVEDADES ----------------

def crear_notificacion(usuario_id, titulo, mensaje, url="/", tipo="general", creada_en=""):
    """Guarda una notificación emergente pendiente para un usuario."""
    conexion = obtener_conexion()
    conexion.execute(
        """
        INSERT INTO notificaciones (usuario_id, titulo, mensaje, url, tipo, enviada, creada_en)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (usuario_id, titulo, mensaje, url, tipo, creada_en),
    )
    conexion.commit()
    conexion.close()


def obtener_notificaciones_pendientes(usuario_id):
    """Devuelve las notificaciones aún no enviadas al dispositivo del usuario."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT * FROM notificaciones
        WHERE usuario_id = ? AND enviada = 0
        ORDER BY id ASC
        """,
        (usuario_id,),
    ).fetchall()
    conexion.close()
    return filas


def obtener_notificaciones_recientes(usuario_id, limite=10):
    """Devuelve las notificaciones más recientes del usuario para el panel del encabezado."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT * FROM notificaciones
        WHERE usuario_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (usuario_id, limite),
    ).fetchall()
    conexion.close()
    return filas


def marcar_notificaciones_enviadas(usuario_id, lista_ids):
    """Marca como enviadas una lista de notificaciones del usuario."""
    if not lista_ids:
        return
    conexion = obtener_conexion()
    marcadores = ",".join("?" for _ in lista_ids)
    conexion.execute(
        f"UPDATE notificaciones SET enviada = 1 WHERE usuario_id = ? AND id IN ({marcadores})",
        [usuario_id] + list(lista_ids),
    )
    conexion.commit()
    conexion.close()


def actualizar_ultimo_recordatorio(usuario_id, fecha_iso):
    """Guarda la fecha y hora del último recordatorio periódico generado."""
    conexion = obtener_conexion()
    conexion.execute(
        "UPDATE usuarios SET ultimo_recordatorio = ? WHERE id = ?",
        (fecha_iso, usuario_id),
    )
    conexion.commit()
    conexion.close()


def obtener_resumen_novedades(fecha_hoy):
    """Obtiene novedades reales de canchas, turnos libres y partidos abiertos."""
    conexion = obtener_conexion()
    ultima_cancha = conexion.execute(
        "SELECT nombre, tipo_futbol, deporte, precio FROM canchas ORDER BY id DESC LIMIT 1"
    ).fetchone()
    total_turnos = conexion.execute(
        "SELECT COUNT(*) AS total FROM horarios WHERE fecha >= ? AND bloqueado = 0",
        (fecha_hoy,),
    ).fetchone()["total"]
    partido_abierto = conexion.execute(
        """
        SELECT partidos.fecha, partidos.hora, partidos.lugar, partidos.deporte,
               equipos.nombre AS nombre_equipo
        FROM partidos
        JOIN equipos ON partidos.equipo_id = equipos.id
        WHERE partidos.fecha >= ?
          AND partidos.id NOT IN (SELECT partido_id FROM solicitudes WHERE estado = 'aceptada')
        ORDER BY partidos.fecha ASC, partidos.hora ASC
        LIMIT 1
        """,
        (fecha_hoy,),
    ).fetchone()
    conexion.close()
    return {
        "ultima_cancha": ultima_cancha,
        "total_turnos": total_turnos,
        "partido_abierto": partido_abierto,
    }
