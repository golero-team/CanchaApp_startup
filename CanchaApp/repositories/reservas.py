"""Consultas de turnos compartidas por reservas web y agenda administrativa."""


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
