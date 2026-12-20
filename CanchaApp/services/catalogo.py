"""Presentación del catálogo con disponibilidad agregada sin consultas por tarjeta."""

from datetime import timedelta

from CanchaApp.config import HORAS_POR_DEFECTO, ahora_colombia, fecha_hora_colombia
from CanchaApp.horas import horas_del_horario
from CanchaApp.db.canchas.catalogo import cargar_catalogo


def enriquecer_canchas(canchas, fecha_hoy, favoritos_ids, deporte_contexto=None):
    from CanchaApp.db.canchas import enriquecer_cancha

    canchas = list(canchas)
    ahora = ahora_colombia()
    fechas = [ahora.date().isoformat(), (ahora.date() + timedelta(days=1)).isoformat()]
    datos = cargar_catalogo([c["id"] for c in canchas], fechas)
    resultado = []
    for cancha in canchas:
        dato = datos[cancha["id"]]
        apertura, cierre = dato["horario"]
        horas = horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO)
        disponibles = []
        for fecha in fechas:
            disponibles.append(sum(
                fecha_hora_colombia(fecha, hora, apertura, cierre) > ahora
                and (fecha, hora) not in dato["ocupados"]
                and (fecha, hora) not in dato["bloqueados"] for hora in horas
            ))
        dato["disponibles"] = disponibles[0] or disponibles[1]
        dato["etiqueta"] = (f"{disponibles[0]} hoy" if disponibles[0] else
                            f"{disponibles[1]} mañana" if disponibles[1] else "Sin turnos")
        resultado.append(enriquecer_cancha(cancha, fecha_hoy, favoritos_ids, deporte_contexto, _datos=dato))
    return resultado
