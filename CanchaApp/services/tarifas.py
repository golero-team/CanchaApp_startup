"""Cálculo puro de tarifas, sin conexiones ni estado global."""

from datetime import date

from CanchaApp.horas import hora_en_rango


def precio_turno(fecha, hora, base, franja2, tarifas):
    try:
        dia = date.fromisoformat(fecha).weekday()
    except ValueError:
        return int(base)
    for tarifa in tarifas:
        dias = {int(x) for x in tarifa["dias_semana"].split(",") if x.isdigit()}
        if dia in dias and hora_en_rango(hora, tarifa["hora_inicio"], tarifa["hora_fin"]):
            return int(tarifa["precio"])
    if franja2 and franja2[0] > 0:
        from CanchaApp.db.canchas import _hora_dentro
        if _hora_dentro(hora, franja2[1], franja2[2]):
            return int(franja2[0])
    return int(base)
