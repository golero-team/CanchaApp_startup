"""Carga por lotes para tarjetas públicas: cantidad fija de consultas por listado."""


from CanchaApp.db.connection import obtener_conexion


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
