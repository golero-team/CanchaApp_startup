"""Operaciones de calificaciones de reservas/canchas (Lista #6, Punto 4)."""

from datetime import timedelta

from CanchaApp.config import ahora_colombia, inicio_turno_fila
from CanchaApp.db.connection import obtener_conexion


ESTADOS_NO_CALIFICABLES = {"cancelada", "no_asistio"}


def reserva_finalizada(fecha_iso, hora_hm, ahora=None, apertura="", cierre=""):
    """True cuando el turno de 1 hora ya terminó (con el horario, la madrugada es del día siguiente)."""
    ahora = ahora or ahora_colombia()
    try:
        fila = {"fecha": fecha_iso, "hora": hora_hm, "hora_apertura": apertura, "hora_cierre": cierre}
        fin_turno = inicio_turno_fila(fila) + timedelta(hours=1)
    except Exception:
        return False
    return fin_turno <= ahora


def puede_calificar_reserva(reserva, ahora=None):
    """Determina si una reserva puede recibir calificación del jugador."""
    if not reserva:
        return False, "La reserva no existe."
    estado = str(reserva["estado"] or "").strip().lower()
    if estado in ESTADOS_NO_CALIFICABLES:
        return False, "No puedes calificar una reserva cancelada o marcada como no asistió."
    def leer(clave):
        try:
            return reserva[clave] or ""
        except (KeyError, IndexError):
            return ""

    if not reserva_finalizada(reserva["fecha"], reserva["hora"], ahora=ahora,
                              apertura=leer("hora_apertura"), cierre=leer("hora_cierre")):
        return False, "Podrás calificar cuando el turno haya finalizado."
    if reserva.get("calificacion_id"):
        return False, "Esta reserva ya fue calificada."
    return True, ""


def obtener_calificacion_por_reserva(reserva_id, conexion_externa=None):
    conexion = conexion_externa or obtener_conexion()
    try:
        return conexion.execute(
            """
            SELECT id, reserva_id, cancha_id, negocio_id, usuario_id, estrellas, comentario, creado_en
            FROM calificaciones_cancha
            WHERE reserva_id = ?
            """,
            (reserva_id,),
        ).fetchone()
    finally:
        if conexion_externa is None:
            conexion.close()


def crear_calificacion_reserva(reserva_id, usuario_id, estrellas, comentario=""):
    """Crea una calificación única por reserva. Devuelve (ok, mensaje)."""
    try:
        estrellas = int(estrellas)
    except (TypeError, ValueError):
        return False, "Selecciona una calificación válida entre 1 y 5 estrellas."
    if estrellas < 1 or estrellas > 5:
        return False, "Selecciona una calificación válida entre 1 y 5 estrellas."

    comentario = (comentario or "").strip()[:500]
    ahora = ahora_colombia()

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        reserva = conexion.execute(
            """
            SELECT reservas.id, reservas.usuario_id, reservas.cancha_id, reservas.fecha, reservas.hora, reservas.estado,
                   canchas.negocio_id, negocios.hora_apertura, negocios.hora_cierre
            FROM reservas
            JOIN canchas ON canchas.id = reservas.cancha_id
            LEFT JOIN negocios ON negocios.id = canchas.negocio_id
            WHERE reservas.id = ?
            """,
            (reserva_id,),
        ).fetchone()
        if not reserva:
            conexion.rollback()
            return False, "La reserva no existe."
        if int(reserva["usuario_id"]) != int(usuario_id):
            conexion.rollback()
            return False, "No puedes calificar una reserva que no es tuya."

        existente = conexion.execute(
            "SELECT id, estrellas, comentario, creado_en FROM calificaciones_cancha WHERE reserva_id = ?",
            (reserva_id,),
        ).fetchone()
        reserva_dict = dict(reserva)
        reserva_dict["calificacion_id"] = existente["id"] if existente else None
        puede, motivo = puede_calificar_reserva(reserva_dict, ahora=ahora)
        if not puede:
            conexion.rollback()
            return False, motivo

        conexion.execute(
            """
            INSERT INTO calificaciones_cancha
                (reserva_id, cancha_id, negocio_id, usuario_id, estrellas, comentario, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reserva_id,
                reserva["cancha_id"],
                reserva["negocio_id"],
                usuario_id,
                estrellas,
                comentario,
                ahora.isoformat(),
            ),
        )
        conexion.commit()
        return True, "Gracias por calificar tu experiencia."
    except Exception:
        conexion.rollback()
        # Colisión de UNIQUE(reserva_id) u otro error de concurrencia.
        existente = obtener_calificacion_por_reserva(reserva_id)
        if existente:
            return False, "Esta reserva ya fue calificada."
        return False, "No se pudo guardar tu calificación. Intenta de nuevo."
    finally:
        conexion.close()


def obtener_resumen_calificaciones_cancha(cancha_id, conexion_externa=None):
    conexion = conexion_externa or obtener_conexion()
    try:
        fila = conexion.execute(
            """
            SELECT COUNT(*) AS total, AVG(estrellas) AS promedio
            FROM calificaciones_cancha
            WHERE cancha_id = ?
            """,
            (cancha_id,),
        ).fetchone()
        total = int(fila["total"] or 0) if fila else 0
        promedio = float(fila["promedio"]) if fila and fila["promedio"] is not None else None
        return {"total": total, "promedio": promedio}
    finally:
        if conexion_externa is None:
            conexion.close()


def obtener_resumen_calificaciones_negocio(negocio_id, conexion_externa=None):
    conexion = conexion_externa or obtener_conexion()
    try:
        fila = conexion.execute(
            """
            SELECT COUNT(*) AS total, AVG(estrellas) AS promedio
            FROM calificaciones_cancha
            WHERE negocio_id = ?
            """,
            (negocio_id,),
        ).fetchone()
        total = int(fila["total"] or 0) if fila else 0
        promedio = float(fila["promedio"]) if fila and fila["promedio"] is not None else None
        return {"total": total, "promedio": promedio}
    finally:
        if conexion_externa is None:
            conexion.close()


def formatear_resumen_calificacion(resumen):
    total = int((resumen or {}).get("total") or 0)
    promedio = (resumen or {}).get("promedio")
    if total <= 0 or promedio is None:
        return {"total": 0, "promedio": None, "texto": "Sin reseñas aún"}
    promedio_red = round(float(promedio) + 1e-9, 1)
    return {
        "total": total,
        "promedio": promedio_red,
        "texto": f"{promedio_red:.1f} ★ ({total})",
    }
