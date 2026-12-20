"""Reservas de uno o dos turnos: validación y escritura en una transacción."""

from CanchaApp.horas import formato_12h
import logging

from CanchaApp.config import HORAS_DISPONIBLES, HORAS_POR_DEFECTO, ahora_colombia
from CanchaApp.db import errors
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.canchas.reservas import (
    MENSAJE_CANCHA_NO_DISPONIBLE,
    cancha_recibe_reservas,
    estado_turno,
    insertar_pago,
    insertar_turno,
)

logger = logging.getLogger(__name__)


def _reservar(usuario_id, cancha, fecha, inicio, duracion, nombre, telefono, *,
              origen, deporte, modalidad, cliente_id=None, estado_pago="pendiente",
              monto_abonado=0, metodo_pago="Efectivo", registrado_por=None, media_hora=False):
    from CanchaApp.db.canchas import calcular_precio_turno, hora_dentro_horario_negocio, negocio_horario
    from CanchaApp.horas import horas_del_horario

    if inicio not in HORAS_DISPONIBLES:
        return False, "La hora seleccionada no es válida.", [], 0
    # Horas seguidas en el orden del día operativo (23:00 -> 00:00 si el negocio cierra de madrugada).
    apertura, cierre = negocio_horario(cancha_id=cancha["id"])
    secuencia = horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO)
    if inicio not in secuencia:
        secuencia = list(HORAS_DISPONIBLES)
    indice = secuencia.index(inicio)
    horas = secuencia[indice:indice + duracion]
    if len(horas) != duracion:
        mensaje = ("No hay una hora siguiente disponible para reservar 2 horas." if origen == "web"
                   else "La duración supera el horario disponible del día.")
        return False, mensaje, [], 0

    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"cancha:{cancha['id']}")
        if not cancha_recibe_reservas(conexion, cancha["id"]):
            conexion.rollback()
            return False, MENSAJE_CANCHA_NO_DISPONIBLE, [], 0
        precios = []
        for hora in horas:
            if not hora_dentro_horario_negocio(hora, cancha_id=cancha["id"], conexion_externa=conexion):
                conexion.rollback()
                return False, f"La hora {formato_12h(hora)} está fuera del horario del negocio.", [], 0
            estado = estado_turno(conexion, cancha["id"], fecha, hora)
            if estado == "bloqueado":
                conexion.rollback()
                return False, f"La hora {formato_12h(hora)} está bloqueada por la cancha.", [], 0
            if estado == "ocupado":
                conexion.rollback()
                if origen == "web":
                    mensaje = f"Para reservar 2 horas necesitas que estén libres {formato_12h(horas[0])} y {formato_12h(hora)}."
                elif duracion == 2:
                    mensaje = f"La duración de 2 horas necesita ambas horas libres; el turno de {formato_12h(hora)} ya está ocupado."
                else:
                    mensaje = "Ese turno ya fue reservado. Elige otra hora."
                return False, mensaje, [], 0
            precio_hora = int(calcular_precio_turno(cancha["id"], fecha, hora, cancha["precio"], conexion) or 0)
            # Media hora: ocupa el turno de esa hora y cobra la mitad de la tarifa.
            precios.append(precio_hora // 2 if media_hora else precio_hora)

        total = sum(precios)
        try:
            abono = max(0, min(int(monto_abonado or 0), total))
        except (TypeError, ValueError):
            abono = 0
        if estado_pago == "pagado":
            abono = total
        restante = abono
        ids = []
        ahora = ahora_colombia().isoformat()
        for hora, precio in zip(horas, precios):
            pago = min(restante, precio)
            restante -= pago
            estado_hora = "pagado" if pago >= precio and precio > 0 else ("abonado" if pago > 0 else "pendiente")
            datos = dict(
                usuario_id=usuario_id, cancha_id=cancha["id"], fecha=fecha, hora=hora, estado="confirmada",
                nombre_reserva=nombre, deporte_reserva=deporte, modalidad_reserva=modalidad,
                origen=origen, estado_pago=estado_hora, monto_abonado=pago,
                precio_aplicado=precio, telefono_reserva=telefono or "",
            )
            if media_hora:
                datos["duracion_min"] = 30
            if origen == "admin":
                datos.update(cliente_id=cliente_id, cliente_nombre=nombre, cliente_telefono=telefono or "",
                             metodo_pago=metodo_pago if pago > 0 else "")
            reserva_id = insertar_turno(conexion, datos)
            ids.append(reserva_id)
            if pago > 0:
                insertar_pago(conexion, reserva_id, pago, metodo_pago,
                              "Abono inicial" if abono < total else "Pago total",
                              ahora, registrado_por or usuario_id)
        conexion.commit()
        if origen == "web":
            mensaje = f"Reserva de 2 horas confirmada ({horas[0]}–{horas[1]})."
        elif duracion == 2:
            mensaje = f"Turnos agendados para {nombre}: {horas[0]}–{horas[-1]} ({duracion} h)."
        elif media_hora:
            mensaje = f"Media hora agendada para {nombre} ({formato_12h(inicio)})."
        else:
            mensaje = f"Turno agendado para {nombre} ({inicio})."
        return True, mensaje, ids, total
    except errors.IntegrityError:
        conexion.rollback()
        logger.exception("Conflicto creando reserva para cancha %s", cancha["id"])
        return False, "Ese turno acaba de ser reservado por otra persona.", [], 0
    except errors.OperationalError:
        conexion.rollback()
        logger.exception("Fallo de base de datos al reservar cancha %s", cancha["id"])
        return False, "El horario no está disponible en este momento. Intenta de nuevo.", [], 0
    finally:
        conexion.close()


def crear_reserva_web_dos_horas(usuario_id, cancha, fecha_iso, hora_inicio, nombre_reserva, telefono, deporte, modalidad):
    return _reservar(usuario_id, cancha, fecha_iso, hora_inicio, 2, nombre_reserva, telefono,
                     origen="web", deporte=deporte, modalidad=modalidad)


def crear_reservas_agenda(dueno_id, cancha, fecha_iso, hora_inicio, duracion, nombre_cliente, telefono,
                         cliente_id, estado_pago, monto_abonado, metodo_pago, registrado_por):
    """duracion: "1" (una hora), "2" (dos horas seguidas) o "media" (media hora, mitad de tarifa)."""
    media_hora = str(duracion) == "media"
    return _reservar(dueno_id, cancha, fecha_iso, hora_inicio, 2 if str(duracion) == "2" else 1,
                     nombre_cliente, telefono, origen="admin", deporte=cancha["deporte"] or "Fútbol",
                     modalidad=cancha["tipo_futbol"] or "", cliente_id=cliente_id, estado_pago=estado_pago,
                     monto_abonado=monto_abonado, metodo_pago=metodo_pago, registrado_por=registrado_por,
                     media_hora=media_hora)
