"""Acceso y reglas de canchas: reservas."""

from datetime import timedelta
from CanchaApp.db import errors as sqlite3
from CanchaApp.config import (
    ESTADOS_PAGO,
    HORAS_DISPONIBLES,
    HORAS_MIN_CANCELACION,
    ahora_colombia,
    fecha_hora_colombia,
)
from CanchaApp.db.connection import obtener_conexion
from .utilidades import _metodo_pago_valido
from .tarifas import calcular_precio_turno, hora_dentro_horario_negocio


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
        conexion.begin_atomic(f"cancha:{cancha_id}")
        cursor = conexion.cursor()

        cancha = cursor.execute(
            "SELECT id, nombre, precio, deporte, tipo_futbol, administrador_id, negocio_id FROM canchas WHERE id = ?",
            (cancha_id,),
        ).fetchone()
        if not cancha:
            conexion.rollback()
            return False, "La cancha seleccionada no existe.", None, 0
        if not cancha_recibe_reservas(conexion, cancha_id):
            conexion.rollback()
            return False, MENSAJE_CANCHA_NO_DISPONIBLE, None, 0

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


def puede_cancelar_jugador(fecha_iso, hora_hm, apertura="", cierre=""):
    """
    Valida en zona America/Bogota si un jugador puede cancelar su reserva:
    - No puede cancelar una reserva que ya pasó.
    - Debe faltar al menos HORAS_MIN_CANCELACION (3 horas) para el inicio.
    """
    ahora = ahora_colombia()
    inicio_turno = fecha_hora_colombia(fecha_iso, hora_hm, apertura, cierre)
    if inicio_turno <= ahora:
        return False, "Esta reserva ya pasó y no se puede cancelar."

    limite = inicio_turno - timedelta(hours=HORAS_MIN_CANCELACION)
    if ahora > limite:
        return False, "Ya no puedes cancelar. Comunícate con la cancha."

    return True, ""


DESTINOS_ABONO = ("retener", "devolver")


def _abono_registrado(cursor, reserva):
    """Dinero neto que la reserva tiene en caja (movimientos reales o abono histórico)."""
    fila = cursor.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(monto), 0) AS total FROM reserva_pagos WHERE reserva_id = ?",
        (reserva["id"],),
    ).fetchone()
    if fila and fila["n"]:
        return max(0, int(fila["total"] or 0))
    return max(0, int(reserva["monto_abonado"] or 0))


def _metodo_principal_pago(cursor, reserva_id):
    fila = cursor.execute(
        """
        SELECT metodo_pago FROM reserva_pagos
        WHERE reserva_id = ? AND monto > 0
        GROUP BY metodo_pago ORDER BY SUM(monto) DESC LIMIT 1
        """,
        (reserva_id,),
    ).fetchone()
    return _metodo_pago_valido(fila["metodo_pago"]) if fila else "Efectivo"


def _aplicar_destino_abono(cursor, reserva_id, abono, destino, actor_id, ahora_iso):
    """Deja registrado en caja qué pasó con el abono de una reserva cancelada."""
    if destino == "devolver":
        cursor.execute(
            """
            INSERT INTO reserva_pagos (reserva_id, monto, metodo_pago, concepto, fecha_registro, registrado_por, tipo_movimiento)
            VALUES (?, ?, ?, 'Devolución de abono por cancelación', ?, ?, 'devolucion')
            """,
            (reserva_id, -abono, _metodo_principal_pago(cursor, reserva_id), ahora_iso, actor_id),
        )
        cursor.execute(
            "UPDATE reservas SET estado_abono = 'devuelto', monto_devuelto = ?, monto_retenido = 0 WHERE id = ?",
            (abono, reserva_id),
        )
    elif destino == "retener":
        cursor.execute(
            "UPDATE reservas SET estado_abono = 'retenido', monto_retenido = ?, monto_devuelto = 0 WHERE id = ?",
            (abono, reserva_id),
        )
    else:
        # Cancelada por el jugador: el dueño decide después desde el cierre de caja.
        cursor.execute(
            "UPDATE reservas SET estado_abono = 'por_definir', monto_retenido = 0, monto_devuelto = 0 WHERE id = ?",
            (reserva_id,),
        )


def resolver_abono_cancelado(reserva_id, administrador_id, destino, actor_id=None):
    """El dueño define si retiene o devuelve el abono de una reserva ya cancelada."""
    if destino not in DESTINOS_ABONO:
        return False, "Elige si retienes o devuelves el abono."
    conexion = obtener_conexion()
    # Bloqueo antes de leer: dos clics casi simultáneos no pueden registrar dos devoluciones.
    conexion.begin_atomic()
    cursor = conexion.cursor()
    reserva = cursor.execute(
        """
        SELECT reservas.* FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
        WHERE reservas.id = ? AND canchas.administrador_id = ?
        """,
        (reserva_id, administrador_id),
    ).fetchone()
    if not reserva or reserva["estado"] != "cancelada" or (reserva["estado_abono"] or "") != "por_definir":
        conexion.close()
        return False, "Esta reserva no tiene un abono pendiente por definir."
    abono = _abono_registrado(cursor, reserva)
    _aplicar_destino_abono(cursor, reserva_id, abono, destino, actor_id or administrador_id, ahora_colombia().isoformat())
    conexion.commit()
    conexion.close()
    return True, "Abono retenido en caja." if destino == "retener" else "Devolución del abono registrada en caja."


def cancelar_reserva(reserva_id, actor_rol, actor_id, motivo="", destino_abono=None):
    """
    Cancela una reserva validando rol, propiedad y regla de 3 horas para jugadores.
    Registra quién canceló, cuándo y motivo, y agrega excepción si pertenece a una reserva fija.

    Si la reserva tiene abono, el negocio debe elegir ``destino_abono``: 'retener' (queda
    como ingreso por cancelación) o 'devolver' (egreso en caja, solo el dueño). El turno
    queda libre en cualquier caso porque la reserva sale de los estados activos.
    """
    conexion = obtener_conexion()
    # Bloqueo antes de leer el estado: si llegan dos cancelaciones a la vez, la segunda
    # espera y ve la reserva ya cancelada, así que el abono no se devuelve dos veces.
    conexion.begin_atomic()
    cursor = conexion.cursor()
    reserva = cursor.execute(
        """
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               canchas.administrador_id AS administrador_id,
               canchas.direccion AS direccion_cancha,
               canchas.telefono AS telefono_cancha,
               negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre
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
        permitido, msg_error = puede_cancelar_jugador(
            reserva["fecha"], reserva["hora"], reserva["hora_apertura"] or "", reserva["hora_cierre"] or ""
        )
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

    abono = _abono_registrado(cursor, reserva)
    if abono > 0 and actor_rol in ("administrador", "empleado"):
        if destino_abono not in DESTINOS_ABONO:
            conexion.close()
            return False, "Esta reserva tiene un abono: elige si se retiene o se devuelve antes de cancelar.", reserva
        if destino_abono == "devolver" and actor_rol != "administrador":
            conexion.close()
            return False, "Solo el dueño del negocio puede autorizar la devolución de un abono.", reserva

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
    if abono > 0:
        _aplicar_destino_abono(
            cursor, reserva_id, abono, destino_abono if actor_rol != "jugador" else None, actor_id, ahora_iso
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
               negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre,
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


# Consultas de turnos compartidas por reservas web y agenda administrativa.

MENSAJE_CANCHA_NO_DISPONIBLE = "Esta cancha no está recibiendo reservas por ahora."


def cancha_recibe_reservas(conexion, cancha_id):
    """True si la cancha existe, está activa y su negocio (si tiene) está activo."""
    fila = conexion.execute(
        """
        SELECT COALESCE(canchas.activa, 1) AS activa, COALESCE(negocios.activo, 1) AS negocio_activo
        FROM canchas LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.id = ?
        """,
        (cancha_id,),
    ).fetchone()
    return bool(fila) and int(fila["activa"]) == 1 and int(fila["negocio_activo"]) == 1


def estado_turno(conexion, cancha_id, fecha, hora):
    bloqueado = conexion.execute(
        "SELECT id FROM horarios WHERE cancha_id=? AND fecha=? AND hora=? AND bloqueado=1",
        (cancha_id, fecha, hora),
    ).fetchone()
    if bloqueado:
        return "bloqueado"
    ocupado = conexion.execute(
        "SELECT id FROM reservas WHERE cancha_id=? AND fecha=? AND hora=? "
        "AND estado IN ('confirmada','pendiente')", (cancha_id, fecha, hora),
    ).fetchone()
    return "ocupado" if ocupado else "libre"


def insertar_turno(conexion, datos):
    # Las claves proceden exclusivamente del servicio, nunca de una petición.
    columnas = tuple(datos)
    cursor = conexion.execute(
        f"INSERT INTO reservas ({', '.join(columnas)}) VALUES ({','.join('?' for _ in columnas)})",
        tuple(datos.values()),
    )
    return cursor.lastrowid


def insertar_pago(conexion, reserva_id, monto, metodo, concepto, fecha, actor_id):
    conexion.execute(
        "INSERT INTO reserva_pagos "
        "(reserva_id,monto,metodo_pago,concepto,fecha_registro,registrado_por) VALUES (?,?,?,?,?,?)",
        (reserva_id, monto, metodo, concepto, fecha, actor_id),
    )
