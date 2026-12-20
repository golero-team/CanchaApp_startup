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
