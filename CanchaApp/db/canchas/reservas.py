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
