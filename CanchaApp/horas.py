"""Formato de horas para mostrar: en BD siempre 24h (HH:MM), en pantalla 12h."""


def formato_12h(valor):
    """Convierte una hora interna ``HH:MM`` (24h) a texto legible ``H:MM AM/PM``.

    En la base de datos y en los ``value`` de los formularios se conserva siempre
    el formato de 24 horas. Este filtro se usa únicamente para mostrar la hora
    al usuario. Si el valor no es una hora válida se devuelve tal cual para no
    romper textos ya formateados (por ejemplo ``—``).
    """
    if valor is None:
        return ""
    texto = str(valor).strip()
    if not texto:
        return ""
    partes = texto.split(":")
    if len(partes) < 2:
        return texto
    try:
        hora = int(partes[0])
        minuto = int(str(partes[1])[:2])
    except (TypeError, ValueError):
        return texto
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return texto
    sufijo = "AM" if hora < 12 else "PM"
    hora_12 = hora % 12 or 12
    return f"{hora_12}:{minuto:02d} {sufijo}"


# ---------------------------------------------------------------------------
# Horarios que cruzan la medianoche
# ---------------------------------------------------------------------------
# Un negocio puede abrir a las 16:00 y cerrar a las 03:00 del día siguiente.
# Los turnos de la madrugada (00:00, 01:00, 02:00) pertenecen al día en que abrió
# el negocio (el "día operativo"): se guardan con esa fecha y la hora real, y se
# muestran al final de la agenda de ese día. Su fecha calendario real es la del
# día siguiente; ``fecha_real_turno`` hace esa conversión.

TODAS_LAS_HORAS = [f"{h:02d}:00" for h in range(24)]


def hora_a_minutos(hora_hm):
    """'HH:MM' -> minutos desde medianoche, o None si no es válido."""
    try:
        h, m = str(hora_hm).strip().split(":")[:2]
        h, m = int(h), int(m[:2])
    except (ValueError, AttributeError):
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def cruza_medianoche(apertura, cierre):
    """True si el horario cierra al día siguiente (cierre menor que apertura)."""
    ap = hora_a_minutos(apertura) if apertura else None
    ci = hora_a_minutos(cierre) if cierre else None
    return ap is not None and ci is not None and ci < ap


def es_madrugada(hora_hm, apertura, cierre):
    """True si el turno cae después de medianoche dentro de un horario que la cruza."""
    if not cruza_medianoche(apertura, cierre):
        return False
    m = hora_a_minutos(hora_hm)
    return m is not None and m < hora_a_minutos(apertura)


def minutos_operativos(hora_hm, apertura="", cierre=""):
    """Minutos desde la medianoche del día operativo (la madrugada suma 24 h).

    Sirve para ordenar y comparar horas de un mismo día operativo: con horario
    16:00 a 03:00, las 01:00 van después de las 23:00.
    """
    m = hora_a_minutos(hora_hm)
    if m is None:
        return None
    if es_madrugada(hora_hm, apertura, cierre):
        m += 24 * 60
    return m


def turno_dentro_horario(hora_hm, apertura, cierre):
    """True si un turno de 1 hora que empieza en hora_hm cabe en el horario.

    La apertura es inclusiva y el cierre exclusivo: si cierra a las 22:00 el
    último turno es el de las 21:00; si cierra a las 03:00, el de las 02:00.
    Sin horario definido, cualquier hora vale.
    """
    if not apertura or not cierre:
        return True
    h = hora_a_minutos(hora_hm)
    i = hora_a_minutos(apertura)
    f = hora_a_minutos(cierre)
    if h is None or i is None or f is None:
        return False
    if f < i:
        return h >= i or h < f
    return i <= h < f


def hora_en_rango(hora_hm, inicio, fin):
    """True si inicio <= hora_hm <= fin; si fin < inicio el rango cruza medianoche."""
    if not inicio or not fin:
        return False
    h = hora_a_minutos(hora_hm)
    i = hora_a_minutos(inicio)
    f = hora_a_minutos(fin)
    if h is None or i is None or f is None:
        return False
    if f < i:
        return h >= i or h <= f
    return i <= h <= f


def horas_del_horario(apertura, cierre, por_defecto):
    """Turnos de un día operativo en orden (la madrugada al final).

    Sin horario definido devuelve ``por_defecto``.
    """
    if not apertura or not cierre:
        return list(por_defecto)
    horas = [h for h in TODAS_LAS_HORAS if turno_dentro_horario(h, apertura, cierre)]
    horas.sort(key=lambda h: minutos_operativos(h, apertura, cierre))
    return horas


def fecha_real_turno(fecha_iso, hora_hm, apertura="", cierre=""):
    """Fecha calendario en que ocurre el turno (la madrugada es el día siguiente)."""
    if not es_madrugada(hora_hm, apertura, cierre):
        return fecha_iso
    from datetime import date, timedelta

    return (date.fromisoformat(fecha_iso) + timedelta(days=1)).isoformat()
