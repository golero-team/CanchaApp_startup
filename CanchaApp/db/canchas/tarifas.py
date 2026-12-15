"""Acceso y reglas de canchas: tarifas."""

from CanchaApp.config import (
    HORAS_DISPONIBLES,
)
from CanchaApp.db.connection import obtener_conexion
from .utilidades import _hora_dentro


def guardar_deportes_cancha(cancha_id, deporte_principal, deportes_extra=None):
    """Registra los deportes disponibles en un establecimiento (principal + adicionales)."""
    lista = [deporte_principal]
    if deportes_extra:
        for dep in deportes_extra:
            if dep and dep not in lista:
                lista.append(dep)

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    # Solo se reemplazan los deportes; las fotos se gestionan en agregar/eliminar_foto_cancha.
    cursor.execute("DELETE FROM cancha_deportes WHERE cancha_id = ?", (cancha_id,))
    for dep in lista:
        cursor.execute(
            "INSERT INTO cancha_deportes (cancha_id, deporte) VALUES (?, ?)",
            (cancha_id, dep),
        )
    conexion.commit()
    conexion.close()


def obtener_deportes_de_cancha(cancha_id, deporte_principal="Fútbol"):
    """Devuelve la lista ordenada de deportes ofrecidos por una cancha."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT deporte FROM cancha_deportes WHERE cancha_id = ? ORDER BY id ASC",
        (cancha_id,),
    ).fetchall()
    conexion.close()

    deportes = [f["deporte"] for f in filas]
    if deporte_principal and deporte_principal not in deportes:
        deportes.insert(0, deporte_principal)
    return deportes


def obtener_tarifas_cancha(cancha_id):
    """Devuelve las tarifas configuradas por día y franja horaria de una cancha."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT * FROM tarifas_cancha WHERE cancha_id = ? ORDER BY hora_inicio ASC, id ASC",
        (cancha_id,),
    ).fetchall()
    conexion.close()
    return filas


def crear_tarifa_cancha(cancha_id, administrador_id, dias_lista, hora_inicio, hora_fin, precio):
    """Crea una tarifa validando propiedad, precio positivo y que no se solape con otra."""
    if precio <= 0:
        return False, "El precio debe ser mayor a cero."
    if hora_inicio > hora_fin or hora_inicio not in HORAS_DISPONIBLES or hora_fin not in HORAS_DISPONIBLES:
        return False, "El rango de horas no es válido."

    dias_unicos = sorted({int(d) for d in dias_lista if str(d).isdigit() and 0 <= int(d) <= 6})
    if not dias_unicos:
        return False, "Selecciona al menos un día de la semana."

    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cancha = cursor.execute(
        "SELECT id FROM canchas WHERE id = ? AND administrador_id = ?",
        (cancha_id, administrador_id),
    ).fetchone()
    if not cancha:
        conexion.close()
        return False, "No puedes modificar tarifas de una cancha que no te pertenece."

    # Validamos que no haya solapamiento de día + franja horaria con tarifas existentes
    existentes = cursor.execute(
        "SELECT dias_semana, hora_inicio, hora_fin FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchall()
    dias_set = set(dias_unicos)
    for tar in existentes:
        tar_dias = {int(x) for x in tar["dias_semana"].split(",") if x.isdigit()}
        if dias_set & tar_dias:
            # Dos rangos cerrados [a, b] y [c, d] se solapan si a <= d y c <= b
            if hora_inicio <= tar["hora_fin"] and tar["hora_inicio"] <= hora_fin:
                conexion.close()
                return False, "Ese rango horario se cruza con otra tarifa en los mismos días."

    cursor.execute(
        """
        INSERT INTO tarifas_cancha (cancha_id, dias_semana, hora_inicio, hora_fin, precio)
        VALUES (?, ?, ?, ?, ?)
        """,
        (cancha_id, ",".join(str(d) for d in dias_unicos), hora_inicio, hora_fin, int(precio)),
    )
    conexion.commit()
    conexion.close()
    return True, "Tarifa guardada correctamente."


def eliminar_tarifa_cancha(tarifa_id, administrador_id):
    """Elimina una tarifa solo si pertenece a una cancha del administrador."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        """
        SELECT tarifas_cancha.id
        FROM tarifas_cancha
        JOIN canchas ON tarifas_cancha.cancha_id = canchas.id
        WHERE tarifas_cancha.id = ? AND canchas.administrador_id = ?
        """,
        (tarifa_id, administrador_id),
    ).fetchone()
    if not fila:
        conexion.close()
        return False
    cursor.execute("DELETE FROM tarifas_cancha WHERE id = ?", (tarifa_id,))
    conexion.commit()
    conexion.close()
    return True


def negocio_horario(cancha_id=None, negocio_id=None, conexion_externa=None):
    """Devuelve (hora_apertura, hora_cierre) del negocio; ('','') si no aplica."""
    conexion = conexion_externa or obtener_conexion()
    cerrar = conexion_externa is None
    try:
        if negocio_id is None and cancha_id is not None:
            fila = conexion.execute("SELECT negocio_id FROM canchas WHERE id = ?", (cancha_id,)).fetchone()
            negocio_id = fila["negocio_id"] if fila else None
        apertura = ""
        cierre = ""
        if negocio_id is not None:
            n = conexion.execute(
                "SELECT hora_apertura, hora_cierre FROM negocios WHERE id = ?", (negocio_id,)
            ).fetchone()
            if n:
                apertura = n["hora_apertura"] or ""
                cierre = n["hora_cierre"] or ""
        return apertura, cierre
    finally:
        if cerrar:
            conexion.close()


def hora_dentro_horario_negocio(hora_hm, cancha_id=None, negocio_id=None, conexion_externa=None):
    """True si hora_hm está dentro de [hora_apertura, hora_cierre] del negocio. Sin rango definido -> True."""
    apertura, cierre = negocio_horario(cancha_id=cancha_id, negocio_id=negocio_id, conexion_externa=conexion_externa)
    if not apertura or not cierre:
        return True
    return _hora_dentro(hora_hm, apertura, cierre)


def calcular_precio_turno(cancha_id, fecha_iso, hora_hm, precio_base=None, conexion_externa=None):
    return calcular_precios_turnos(cancha_id, fecha_iso, [hora_hm], precio_base, conexion_externa)[hora_hm]


def calcular_precios_turnos(cancha_id, fecha_iso, horas, precio_base=None, conexion_externa=None):
    """Calcula el precio aplicable según:
    1) tarifas por día/hora personalizadas (tarifas_cancha),
    2) doble tarifa horaria de la cancha: franja 2 (precio_hora_2) si cae en [franja2_inicio, franja2_fin],
    3) franja 1 base (precio / precio_hora)."""
    cerrar = conexion_externa is None
    conexion = conexion_externa or obtener_conexion()

    franja2 = None
    if cancha_id is not None:
        fila_cancha = conexion.execute(
            "SELECT precio, precio_hora_2, franja2_inicio, franja2_fin FROM canchas WHERE id = ?",
            (cancha_id,),
        ).fetchone()
        if fila_cancha:
            if precio_base is None:
                precio_base = int(fila_cancha["precio"] or 0)
            franja2 = (
                int(fila_cancha["precio_hora_2"] or 0),
                fila_cancha["franja2_inicio"] or "",
                fila_cancha["franja2_fin"] or "",
            )
    if precio_base is None:
        precio_base = 0

    tarifas = conexion.execute(
        "SELECT dias_semana, hora_inicio, hora_fin, precio FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchall()
    if cerrar:
        conexion.close()

    from CanchaApp.services.tarifas import precio_turno
    return {hora: precio_turno(fecha_iso, hora, precio_base, franja2, tarifas) for hora in horas}


def obtener_precio_minimo_cancha(cancha_id, precio_base):
    """Devuelve el precio más bajo disponible (base o tarifa especial) para mostrar 'Desde $X'."""
    conexion = obtener_conexion()
    fila = conexion.execute(
        "SELECT MIN(precio) AS minimo, COUNT(*) AS total FROM tarifas_cancha WHERE cancha_id = ?",
        (cancha_id,),
    ).fetchone()
    conexion.close()

    if fila and fila["total"] > 0 and fila["minimo"] is not None:
        return min(int(precio_base), int(fila["minimo"])), True
    return int(precio_base), False
