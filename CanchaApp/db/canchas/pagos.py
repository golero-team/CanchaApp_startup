"""Acceso y reglas de canchas: pagos."""

from CanchaApp.db import errors as sqlite3
from CanchaApp.config import (
    METODOS_PAGO,
    ahora_colombia,
    inicio_turno_fila,
)
from CanchaApp.db.connection import obtener_conexion
from .utilidades import _solo_digitos


def registrar_pago_reserva(reserva_id, administrador_id, monto, metodo_pago="Efectivo", concepto="",
                          registrado_por=None, negocio_id=None):
    """Registra un movimiento real en reserva_pagos y recalcula el estado de pago.

    administrador_id es el dueño del negocio (para empleados se resuelve en la ruta).
    negocio_id limita la operación a las canchas de ese negocio (empleados).
    Devuelve (ok, mensaje, datos) con total_pagado y saldo_pendiente.
    """
    try:
        monto = int(monto)
    except (TypeError, ValueError):
        return False, "El monto del pago no es válido.", {}
    if monto <= 0:
        return False, "El monto del pago debe ser mayor a cero.", {}
    if metodo_pago not in METODOS_PAGO:
        return False, "Selecciona un método de pago válido (Efectivo, Transferencia o Tarjeta).", {}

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
              AND (CAST(? AS INTEGER) IS NULL OR canchas.negocio_id = ?)
            """,
            (reserva_id, administrador_id, negocio_id, negocio_id),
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
                   negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre,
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

        try:
            turno_empezo = inicio_turno_fila(reserva) <= ahora_colombia()
        except ValueError:
            turno_empezo = False
        if not turno_empezo:
            conexion.rollback()
            return False, "Solo puedes marcar «No asistió» cuando el turno ya empezó.", {}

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
                        (CAST(? AS INTEGER) IS NOT NULL AND usuario_id = ?)
                        OR (? != '' AND REPLACE(REPLACE(REPLACE(telefono,' ',''),'+',''),'-','') = ?)
                        OR (lower(trim(nombre)) = lower(trim(?)))
                  )
                ORDER BY CASE
                    WHEN CAST(? AS INTEGER) IS NOT NULL AND usuario_id = ? THEN 0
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
