"""Operaciones de base de datos para usuarios, perfil, favoritos y suscripciones."""

import hashlib
import hmac
from datetime import timedelta
from CanchaApp.db import errors as sqlite3

from CanchaApp.config import MESES_GRATIS_BETA, hoy_colombia
from CanchaApp.db.connection import obtener_conexion


def registrar_usuario(nombre, correo, contrasena_hash, tipo_usuario, telefono=""):
    """Guarda un nuevo usuario y, si es administrador, inicializa su plan Beta gratuito."""
    correo = (correo or "").strip().lower()
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    cursor.execute(
        """
        INSERT INTO usuarios (nombre, correo, contrasena, tipo_usuario, telefono)
        VALUES (?, ?, ?, ?, ?)
        """,
        (nombre, correo, contrasena_hash, tipo_usuario, telefono),
    )
    usuario_id = cursor.lastrowid
    if tipo_usuario == "administrador":
        hoy = hoy_colombia()
        fin_beta = (hoy + timedelta(days=30 * MESES_GRATIS_BETA)).isoformat()
        cursor.execute(
            """
            INSERT OR IGNORE INTO suscripciones (administrador_id, estado, fecha_inicio, fecha_fin)
            VALUES (?, 'beta', ?, ?)
            """,
            (usuario_id, hoy.isoformat(), fin_beta),
        )
    conexion.commit()
    conexion.close()
    return usuario_id


def buscar_usuario_por_correo(correo):
    """Busca un usuario por su correo electrónico (normalizado .strip().lower())."""
    conexion = obtener_conexion()
    usuario = conexion.execute(
        "SELECT * FROM usuarios WHERE lower(trim(correo)) = ?",
        ((correo or "").strip().lower(),),
    ).fetchone()
    conexion.close()
    return usuario


def normalizar_cedula(texto):
    """Deja solo los dígitos de una cédula ("1.023.456-7" -> "10234567").

    Devuelve '' si no parece una cédula (entre 5 y 12 dígitos).
    """
    digitos = "".join(ch for ch in (texto or "") if ch.isdigit())
    return digitos if 5 <= len(digitos) <= 12 else ""


def buscar_usuario_por_cedula(cedula):
    """Busca un usuario por su cédula (normalizada a solo dígitos)."""
    cedula = normalizar_cedula(cedula)
    if not cedula:
        return None
    conexion = obtener_conexion()
    usuario = conexion.execute(
        "SELECT * FROM usuarios WHERE cedula = ?",
        (cedula,),
    ).fetchone()
    conexion.close()
    return usuario


def correo_interno_empleado(cedula):
    """Correo de relleno para empleados sin correo (la columna correo es obligatoria).

    Usa el dominio reservado .invalid: nunca se entrega ningún correo a esa dirección.
    """
    return f"{cedula}@empleado.golero.invalid"


def es_correo_interno(correo):
    """True si el correo es el de relleno de un empleado que entra solo con cédula."""
    return (correo or "").endswith("@empleado.golero.invalid")


def buscar_usuario_por_id(usuario_id):
    """Busca un usuario por su identificador."""
    conexion = obtener_conexion()
    usuario = conexion.execute(
        "SELECT * FROM usuarios WHERE id = ?",
        (usuario_id,),
    ).fetchone()
    conexion.close()
    return usuario


def actualizar_perfil_usuario(usuario_id, nuevo_nombre, ruta_foto, deportes_favoritos=None, telefono=None):
    """Actualiza el nombre, fotografía, teléfono y deportes favoritos del usuario."""
    conexion = obtener_conexion()
    campos = ["nombre = ?", "foto = ?"]
    valores = [nuevo_nombre, ruta_foto]

    if deportes_favoritos is not None:
        campos.append("deportes_favoritos = ?")
        valores.append(",".join(deportes_favoritos))
    if telefono is not None:
        campos.append("telefono = ?")
        valores.append(telefono)

    valores.append(usuario_id)
    conexion.execute(f"UPDATE usuarios SET {', '.join(campos)} WHERE id = ?", valores)
    conexion.commit()
    conexion.close()


def actualizar_correo_usuario(usuario_id, correo):
    """Actualiza el correo (normalizado .strip().lower()). El caller debe verificar duplicados."""
    conexion = obtener_conexion()
    conexion.execute(
        "UPDATE usuarios SET correo = ? WHERE id = ?",
        ((correo or "").strip().lower(), usuario_id),
    )
    conexion.commit()
    conexion.close()


def actualizar_telefono_usuario(usuario_id, telefono):
    """Actualiza el celular del usuario (usado al reservar si aún no lo tenía)."""
    conexion = obtener_conexion()
    conexion.execute("UPDATE usuarios SET telefono = ? WHERE id = ?", (telefono, usuario_id))
    conexion.commit()
    conexion.close()


MAX_INTENTOS_RECUPERACION = 5


def _huella_codigo(usuario_id, codigo):
    """Huella del código de recuperación: en la base nunca queda el código en claro."""
    texto = f"golero-recuperacion:{usuario_id}:{(codigo or '').strip()}"
    return "sha256$" + hashlib.sha256(texto.encode("utf-8")).hexdigest()


def guardar_codigo_recuperacion(usuario_id, codigo, fecha_expira):
    """Guarda la huella del código temporal, su vencimiento y reinicia los intentos."""
    conexion = obtener_conexion()
    conexion.execute(
        """
        UPDATE usuarios
        SET codigo_recuperacion = ?, codigo_expira = ?, intentos_recuperacion = 0
        WHERE id = ?
        """,
        (_huella_codigo(usuario_id, codigo), fecha_expira, usuario_id),
    )
    conexion.commit()
    conexion.close()


def verificar_codigo_recuperacion(usuario_id, codigo):
    """Gasta un intento y compara el código.

    Devuelve 'ok', 'incorrecto' o 'bloqueado'. Tras MAX_INTENTOS_RECUPERACION fallos
    el código se anula y hay que pedir uno nuevo. El intento se descuenta con un
    UPDATE condicional, así que dos peticiones simultáneas no pueden pasarse del límite.
    """
    conexion = obtener_conexion()
    cursor = conexion.execute(
        """
        UPDATE usuarios
        SET intentos_recuperacion = COALESCE(intentos_recuperacion, 0) + 1
        WHERE id = ? AND codigo_recuperacion <> ''
          AND COALESCE(intentos_recuperacion, 0) < ?
        """,
        (usuario_id, MAX_INTENTOS_RECUPERACION),
    )
    if cursor.rowcount == 0:
        conexion.commit()
        conexion.close()
        return "bloqueado"
    fila = conexion.execute(
        "SELECT codigo_recuperacion, intentos_recuperacion FROM usuarios WHERE id = ?",
        (usuario_id,),
    ).fetchone()
    guardado = (fila["codigo_recuperacion"] or "") if fila else ""
    correcto = bool(guardado) and hmac.compare_digest(guardado, _huella_codigo(usuario_id, codigo))
    if not correcto and fila and int(fila["intentos_recuperacion"] or 0) >= MAX_INTENTOS_RECUPERACION:
        conexion.execute(
            "UPDATE usuarios SET codigo_recuperacion = '', codigo_expira = '' WHERE id = ?",
            (usuario_id,),
        )
        conexion.commit()
        conexion.close()
        return "bloqueado"
    conexion.commit()
    conexion.close()
    return "ok" if correcto else "incorrecto"


def actualizar_contrasena_usuario(usuario_id, nueva_contrasena_hash):
    """Actualiza el hash de contraseña y limpia el código usado."""
    conexion = obtener_conexion()
    conexion.execute(
        """
        UPDATE usuarios
        SET contrasena = ?, codigo_recuperacion = '', codigo_expira = '',
            intentos_recuperacion = 0
        WHERE id = ?
        """,
        (nueva_contrasena_hash, usuario_id),
    )
    conexion.commit()
    conexion.close()


# ---------------- SUSCRIPCIÓN BASE (FASE 8) ----------------

def obtener_suscripcion_admin(administrador_id):
    """Devuelve el estado de suscripción del administrador (creando Beta si no existe)."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        "SELECT * FROM suscripciones WHERE administrador_id = ?",
        (administrador_id,),
    ).fetchone()
    if not fila:
        hoy = hoy_colombia()
        fin_beta = (hoy + timedelta(days=30 * MESES_GRATIS_BETA)).isoformat()
        cursor.execute(
            """
            INSERT OR IGNORE INTO suscripciones (administrador_id, estado, fecha_inicio, fecha_fin)
            VALUES (?, 'beta', ?, ?)
            """,
            (administrador_id, hoy.isoformat(), fin_beta),
        )
        conexion.commit()
        fila = cursor.execute(
            "SELECT * FROM suscripciones WHERE administrador_id = ?",
            (administrador_id,),
        ).fetchone()
    conexion.close()
    return fila


# ---------------- FAVORITOS DE CANCHAS ----------------

def alternar_favorito(usuario_id, cancha_id):
    """Agrega o quita una cancha de los favoritos del usuario."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    existente = cursor.execute(
        "SELECT id FROM favoritos WHERE usuario_id = ? AND cancha_id = ?",
        (usuario_id, cancha_id),
    ).fetchone()

    if existente:
        cursor.execute("DELETE FROM favoritos WHERE id = ?", (existente["id"],))
        guardado = False
    else:
        cursor.execute(
            "INSERT INTO favoritos (usuario_id, cancha_id) VALUES (?, ?)",
            (usuario_id, cancha_id),
        )
        guardado = True

    conexion.commit()
    conexion.close()
    return guardado


def obtener_ids_favoritos(usuario_id):
    """Devuelve un conjunto (set) con los IDs de canchas favoritas del usuario."""
    if not usuario_id:
        return set()
    conexion = obtener_conexion()
    filas = conexion.execute(
        "SELECT cancha_id FROM favoritos WHERE usuario_id = ?",
        (usuario_id,),
    ).fetchall()
    conexion.close()
    return {fila["cancha_id"] for fila in filas}


# ---------------- FASE 4: EMPLEADOS DEL NEGOCIO ----------------

def crear_empleado(negocio_id, dueno_id, nombre, cedula, contrasena_hash, telefono="", correo=""):
    """Crea una cuenta de empleado vinculada a un negocio del dueño autenticado.

    El empleado entra con su cédula y contraseña; el correo es opcional.
    Devuelve (empleado_id, error). Cédula y correo deben ser únicos.
    """
    cedula = normalizar_cedula(cedula)
    if not cedula:
        return None, "Ingresa una cédula válida (solo números, entre 5 y 12 dígitos)."
    correo = (correo or "").strip().lower() or correo_interno_empleado(cedula)

    conexion = obtener_conexion()
    try:
        negocio = conexion.execute(
            "SELECT id FROM negocios WHERE id = ? AND administrador_id = ?",
            (negocio_id, dueno_id),
        ).fetchone()
        if not negocio:
            return None, "No puedes vincular empleados a un negocio que no te pertenece."

        if conexion.execute("SELECT id FROM usuarios WHERE cedula = ?", (cedula,)).fetchone():
            return None, "Esa cédula ya está registrada."
        existente = conexion.execute(
            "SELECT id FROM usuarios WHERE lower(trim(correo)) = ?",
            (correo,),
        ).fetchone()
        if existente:
            return None, "Ese correo ya está registrado. Usa otro o déjalo vacío."

        cursor = conexion.cursor()
        cursor.execute(
            """
            INSERT INTO usuarios (nombre, correo, cedula, contrasena, tipo_usuario, telefono, negocio_id, activo)
            VALUES (?, ?, ?, ?, 'empleado', ?, ?, 1)
            """,
            (nombre, correo, cedula, contrasena_hash, telefono or "", negocio_id),
        )
        conexion.commit()
        return cursor.lastrowid, None
    except sqlite3.IntegrityError:
        conexion.rollback()
        return None, "Esa cédula o ese correo ya están registrados."
    finally:
        conexion.close()


def listar_empleados(dueno_id):
    """Lista las cuentas de empleado de todos los negocios del dueño, con su negocio."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT usuarios.id, usuarios.nombre, usuarios.correo, usuarios.cedula, usuarios.telefono,
               usuarios.activo, usuarios.negocio_id, negocios.nombre AS negocio_nombre
        FROM usuarios
        JOIN negocios ON usuarios.negocio_id = negocios.id
        WHERE usuarios.tipo_usuario = 'empleado' AND negocios.administrador_id = ?
        ORDER BY negocios.nombre ASC, usuarios.nombre ASC
        """,
        (dueno_id,),
    ).fetchall()
    conexion.close()
    return filas


def alternar_activo_empleado(empleado_id, dueno_id):
    """Activa/desactiva una cuenta de empleado. Devuelve (ok, nuevo_estado, mensaje)."""
    conexion = obtener_conexion()
    try:
        fila = conexion.execute(
            """
            SELECT usuarios.id, usuarios.activo
            FROM usuarios
            JOIN negocios ON usuarios.negocio_id = negocios.id
            WHERE usuarios.id = ? AND usuarios.tipo_usuario = 'empleado'
              AND negocios.administrador_id = ?
            """,
            (empleado_id, dueno_id),
        ).fetchone()
        if not fila:
            return False, None, "Empleado no encontrado en tus negocios."
        actual = fila["activo"] if fila["activo"] is not None else 1
        nuevo = 0 if actual else 1
        conexion.execute("UPDATE usuarios SET activo = ? WHERE id = ?", (nuevo, empleado_id))
        conexion.commit()
        return True, nuevo, "Empleado activado." if nuevo else "Empleado desactivado."
    finally:
        conexion.close()


def obtener_dueno_y_negocio_empleado(empleado_id):
    """Devuelve (administrador_id, negocio_id) del empleado, o (None, None)."""
    conexion = obtener_conexion()
    fila = conexion.execute(
        """
        SELECT negocios.administrador_id AS dueno_id, usuarios.negocio_id AS negocio_id, usuarios.activo
        FROM usuarios
        JOIN negocios ON usuarios.negocio_id = negocios.id
        WHERE usuarios.id = ? AND usuarios.tipo_usuario = 'empleado'
        """,
        (empleado_id,),
    ).fetchone()
    conexion.close()
    if not fila:
        return None, None
    return fila["dueno_id"], fila["negocio_id"]

