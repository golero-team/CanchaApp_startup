"""Operaciones de base de datos para negocios (marca) que agrupan varias canchas."""

import re

from CanchaApp.config import ahora_colombia
from CanchaApp.db.connection import obtener_conexion

COLOR_MARCA_DEFECTO = "#0066EE"


def color_marca_valido(valor):
    """Acepta únicamente colores hexadecimales de la forma #RRGGBB."""
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", valor or ""))


def crear_negocio(
    administrador_id,
    nombre,
    slogan,
    descripcion,
    direccion,
    telefono="",
    logo="",
    color=COLOR_MARCA_DEFECTO,
    maps_url=None,
    latitud=None,
    longitud=None,
):
    """Registra un negocio (marca) del administrador y devuelve su id."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        INSERT INTO negocios (administrador_id, nombre, slogan, descripcion, direccion, telefono, logo, color,
                              maps_url, latitud, longitud, creado_en)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            administrador_id, nombre, slogan, descripcion, direccion, telefono, logo, color,
            maps_url, latitud, longitud, ahora_colombia().isoformat(),
        ),
    )
    negocio_id = cursor.lastrowid
    conexion.commit()
    conexion.close()
    return negocio_id


def obtener_negocio_por_id(negocio_id):
    """Devuelve un negocio con el nombre de su administrador, o None."""
    conexion = obtener_conexion()
    negocio = conexion.execute(
        """
        SELECT negocios.*, usuarios.nombre AS nombre_administrador
        FROM negocios
        JOIN usuarios ON negocios.administrador_id = usuarios.id
        WHERE negocios.id = ?
        """,
        (negocio_id,),
    ).fetchone()
    conexion.close()
    return negocio


def obtener_negocios_por_administrador(administrador_id):
    """Lista los negocios de un administrador con su total de canchas."""
    conexion = obtener_conexion()
    negocios = conexion.execute(
        """
        SELECT negocios.*,
               (SELECT COUNT(*) FROM canchas WHERE canchas.negocio_id = negocios.id) AS total_canchas
        FROM negocios
        WHERE negocios.administrador_id = ?
        ORDER BY negocios.id ASC
        """,
        (administrador_id,),
    ).fetchall()
    conexion.close()
    return negocios


def actualizar_negocio(
    negocio_id,
    administrador_id,
    nombre,
    slogan,
    descripcion,
    direccion,
    telefono,
    logo,
    color,
    portada=None,
    ciudad=None,
    maps_url=None,
    hora_apertura=None,
    hora_cierre=None,
    activo=None,
    puntos_activo=None,
    horas_meta_premio=None,
    descripcion_premio=None,
    latitud=None,
    longitud=None,
):
    """Actualiza la marca del negocio y propaga dirección y teléfono a todas sus canchas.

    Campos visuales/de contacto (portada, ciudad, maps_url, horario, activo) son opcionales:
    si se pasan como None se conservan los valores actuales (COALESCE)."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        UPDATE negocios
        SET nombre = ?, slogan = ?, descripcion = ?, direccion = ?, telefono = ?, logo = ?, color = ?,
            portada = COALESCE(?, portada),
            ciudad = COALESCE(?, ciudad),
            maps_url = COALESCE(?, maps_url),
            hora_apertura = COALESCE(?, hora_apertura),
            hora_cierre = COALESCE(?, hora_cierre),
            activo = COALESCE(?, activo),
            puntos_activo = COALESCE(?, puntos_activo),
            horas_meta_premio = COALESCE(?, horas_meta_premio),
            descripcion_premio = COALESCE(?, descripcion_premio),
            latitud = COALESCE(?, latitud),
            longitud = COALESCE(?, longitud)
        WHERE id = ? AND administrador_id = ?
        """,
        (
            nombre,
            slogan,
            descripcion,
            direccion,
            telefono,
            logo,
            color,
            portada,
            ciudad,
            maps_url,
            hora_apertura,
            hora_cierre,
            activo,
            puntos_activo,
            horas_meta_premio,
            descripcion_premio,
            latitud,
            longitud,
            negocio_id,
            administrador_id,
        ),
    )
    if cursor.rowcount == 0:
        conexion.close()
        return False
    cursor.execute(
        "UPDATE canchas SET direccion = ?, telefono = ? WHERE negocio_id = ? AND administrador_id = ?",
        (direccion, telefono, negocio_id, administrador_id),
    )
    conexion.commit()
    conexion.close()
    return True


def obtener_metricas_negocio_hoy(negocio_id, fecha_iso):
    """Métricas operativas de HOY para el panel del dueño de un negocio.

    Devuelve total_canchas, reservas_hoy (confirmadas + pendientes) e ingresos_hoy (COP)."""
    conexion = obtener_conexion()
    total_canchas = conexion.execute(
        "SELECT COUNT(*) AS n FROM canchas WHERE negocio_id = ?", (negocio_id,)
    ).fetchone()["n"]
    fila = conexion.execute(
        """
        SELECT COUNT(*) AS reservas, COALESCE(SUM(reservas.precio_aplicado), 0) AS ingresos
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        WHERE canchas.negocio_id = ?
          AND reservas.fecha = ?
          AND reservas.estado IN ('confirmada', 'pendiente')
        """,
        (negocio_id, fecha_iso),
    ).fetchone()
    conexion.close()
    return {
        "total_canchas": total_canchas,
        "reservas_hoy": fila["reservas"],
        "ingresos_hoy": fila["ingresos"],
    }


def eliminar_negocio(negocio_id, administrador_id):
    """Elimina un negocio solo si es del administrador y ya no tiene canchas (evita perder historial)."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    negocio = cursor.execute(
        "SELECT id FROM negocios WHERE id = ? AND administrador_id = ?",
        (negocio_id, administrador_id),
    ).fetchone()
    if not negocio:
        conexion.close()
        return False, "No puedes eliminar un negocio que no te pertenece."
    total = cursor.execute("SELECT COUNT(*) AS n FROM canchas WHERE negocio_id = ?", (negocio_id,)).fetchone()["n"]
    if total > 0:
        conexion.close()
        return False, "Primero elimina las canchas de este negocio. Así no pierdes su historial por accidente."
    cursor.execute("DELETE FROM negocios WHERE id = ? AND administrador_id = ?", (negocio_id, administrador_id))
    conexion.commit()
    conexion.close()
    return True, "Negocio eliminado."


def obtener_canchas_de_negocio(negocio_id):
    """Canchas de un negocio (con datos de marca) ordenadas por deporte y modalidad."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT canchas.*, usuarios.nombre AS nombre_administrador,
               negocios.nombre AS negocio_nombre, negocios.logo AS negocio_logo, negocios.color AS negocio_color
        FROM canchas
        JOIN usuarios ON canchas.administrador_id = usuarios.id
        JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE negocios.id = ?
        ORDER BY canchas.deporte ASC, canchas.tipo_futbol ASC, canchas.id ASC
        """,
        (negocio_id,),
    ).fetchall()
    conexion.close()
    return filas


def obtener_negocios_con_ubicacion():
    """Negocios activos con latitud/longitud para el mapa interactivo (solo los que tienen ubicación)."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT negocios.*,
               (SELECT COUNT(*) FROM canchas WHERE canchas.negocio_id = negocios.id) AS total_canchas,
               (SELECT MIN(canchas.precio) FROM canchas WHERE canchas.negocio_id = negocios.id AND COALESCE(canchas.activa, 1) = 1) AS precio_minimo
        FROM negocios
        WHERE latitud IS NOT NULL AND longitud IS NOT NULL AND COALESCE(activo, 1) = 1
        ORDER BY negocios.nombre ASC
        """
    ).fetchall()
    salida = []
    for f in filas:
        item = dict(f)
        item["deportes"] = _deportes_del_negocio(conexion, f["id"])
        salida.append(item)
    conexion.close()
    return salida


def obtener_negocios_destacados(limite=5):
    """Negocios activos para 'Canchas destacadas' (perfil de complejo): portada, logo, ciudad,
    total canchas activas, tarifa mínima y deportes ofrecidos."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT negocios.*,
               (SELECT COUNT(*) FROM canchas WHERE canchas.negocio_id = negocios.id AND COALESCE(canchas.activa,1)=1) AS total_canchas,
               (SELECT MIN(canchas.precio) FROM canchas WHERE canchas.negocio_id = negocios.id AND COALESCE(canchas.activa,1)=1) AS precio_desde
        FROM negocios
        WHERE COALESCE(negocios.activo, 1) = 1
          AND (SELECT COUNT(*) FROM canchas WHERE canchas.negocio_id = negocios.id AND COALESCE(canchas.activa,1)=1) > 0
        ORDER BY negocios.id ASC
        LIMIT ?
        """,
        (int(limite),),
    ).fetchall()
    salida = []
    for n in filas:
        item = dict(n)
        item["deportes"] = _deportes_del_negocio(conexion, n["id"])
        salida.append(item)
    conexion.close()
    return salida


def _deportes_del_negocio(conexion, negocio_id):
    """Deportes que ofrecen las canchas activas de un negocio (sin repetir, en orden)."""
    canchas = conexion.execute(
        "SELECT deporte FROM canchas WHERE negocio_id = ? AND COALESCE(activa,1)=1", (negocio_id,)
    ).fetchall()
    deportes = []
    for c in canchas:
        d = c["deporte"] or "Fútbol"
        if d not in deportes:
            deportes.append(d)
    extra = conexion.execute(
        "SELECT DISTINCT cancha_deportes.deporte FROM cancha_deportes JOIN canchas ON cancha_deportes.cancha_id=canchas.id "
        "WHERE canchas.negocio_id = ? AND COALESCE(canchas.activa,1)=1", (negocio_id,)
    ).fetchall()
    for e in extra:
        if e["deporte"] not in deportes:
            deportes.append(e["deporte"])
    return deportes
