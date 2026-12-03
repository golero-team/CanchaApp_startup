"""Conexión SQLite protegida y migraciones consolidadas, seguras e idempotentes de Ready Match."""

from datetime import timedelta
import os
import sqlite3

from config import MESES_GRATIS_BETA, METODO_PAGO_HISTORICO, RUTA_BD, ahora_colombia, hoy_colombia

# Nombre visible de una cancha dentro de su negocio: "Negocio · Cancha" (requiere LEFT JOIN negocios)
SQL_NOMBRE_COMPLETO = (
    "CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) "
    "THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END"
)


def _verificar_bd_existe(ruta=RUTA_BD, permitir_crear=False):
    """Impide crear una base vacía en silencio si el archivo esperado no existe."""
    if os.path.exists(ruta):
        return
    if permitir_crear or os.environ.get("INICIALIZAR_BD", "0") == "1":
        return
    raise FileNotFoundError(
        f"[Ready Match] No se encontró la base de datos en la ruta esperada: {ruta}\n"
        "La aplicación se detuvo para evitar crear una base vacía por accidente.\n"
        "Restaura una copia desde backups/ o inicia intencionalmente una base nueva con "
        "INICIALIZAR_BD=1 python app.py."
    )


def obtener_conexion(permitir_crear=False):
    """Abre una conexión SQLite con WAL, sincronización normal, timeout y llaves foráneas activas.

    WAL + timeout=15.0 evitan los bloqueos ('database is locked') en horas pico y permiten
    lecturas concurrentes mientras se escribe una reserva.
    """
    _verificar_bd_existe(RUTA_BD, permitir_crear=permitir_crear)
    conexion = sqlite3.connect(RUTA_BD, timeout=15.0)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA journal_mode = WAL")
    conexion.execute("PRAGMA synchronous = NORMAL")
    conexion.execute("PRAGMA foreign_keys = ON")
    conexion.execute("PRAGMA busy_timeout = 15000")
    return conexion


def _agregar_columna_si_falta(cursor, tabla, columna, definicion):
    """Agrega una columna a una tabla existente sin perder registros previos."""
    existentes = [fila["name"] for fila in cursor.execute(f"PRAGMA table_info({tabla})").fetchall()]
    if columna not in existentes:
        cursor.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")


def crear_tablas(permitir_crear=False):
    """
    Aplica las migraciones consolidadas (01 a 11) de forma no destructiva e idempotente.
    Solo crea el archivo de base de datos si ya existe o si permitir_crear=True / INICIALIZAR_BD=1.
    """
    conexion = obtener_conexion(permitir_crear=permitir_crear)
    cursor = conexion.cursor()

    # Migración 01: Usuarios (jugadores y administradores) + columnas de perfil y celular
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            correo TEXT NOT NULL UNIQUE,
            contrasena TEXT NOT NULL,
            tipo_usuario TEXT NOT NULL,
            foto TEXT NOT NULL DEFAULT '',
            codigo_recuperacion TEXT NOT NULL DEFAULT '',
            codigo_expira TEXT NOT NULL DEFAULT '',
            ultimo_recordatorio TEXT NOT NULL DEFAULT '',
            deportes_favoritos TEXT NOT NULL DEFAULT '',
            telefono TEXT NOT NULL DEFAULT ''
        )
    """)
    _agregar_columna_si_falta(cursor, "usuarios", "foto", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "codigo_recuperacion", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "codigo_expira", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "ultimo_recordatorio", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "deportes_favoritos", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "telefono", "TEXT NOT NULL DEFAULT ''")

    # Migración 02: Canchas / establecimientos deportivos (tipo_futbol se conserva intacta)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS canchas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            direccion TEXT NOT NULL,
            precio INTEGER NOT NULL,
            tipo_futbol TEXT NOT NULL,
            imagen TEXT NOT NULL,
            administrador_id INTEGER NOT NULL,
            deporte TEXT NOT NULL DEFAULT 'Fútbol',
            tipo_cancha TEXT NOT NULL DEFAULT 'Sintética',
            descripcion TEXT NOT NULL DEFAULT '',
            caracteristicas TEXT NOT NULL DEFAULT '',
            telefono TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (administrador_id) REFERENCES usuarios(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "canchas", "deporte", "TEXT NOT NULL DEFAULT 'Fútbol'")
    _agregar_columna_si_falta(cursor, "canchas", "tipo_cancha", "TEXT NOT NULL DEFAULT 'Sintética'")
    _agregar_columna_si_falta(cursor, "canchas", "descripcion", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "canchas", "caracteristicas", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "canchas", "telefono", "TEXT NOT NULL DEFAULT ''")

    # Migración 03: Deportes adicionales, tarifas por horario y favoritos
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cancha_deportes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cancha_id INTEGER NOT NULL,
            deporte TEXT NOT NULL,
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)

    # 2c. Tarifas por horario y día de la semana (Fase 3)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tarifas_cancha (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cancha_id INTEGER NOT NULL,
            dias_semana TEXT NOT NULL,
            hora_inicio TEXT NOT NULL,
            hora_fin TEXT NOT NULL,
            precio INTEGER NOT NULL,
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)

    # 2d. Favoritos de canchas
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS favoritos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            cancha_id INTEGER NOT NULL,
            UNIQUE(usuario_id, cancha_id),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)

    # Migración 04: Horarios y bloqueos de turnos
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS horarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cancha_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL,
            bloqueado INTEGER NOT NULL DEFAULT 0,
            motivo_bloqueo TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "horarios", "motivo_bloqueo", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "horarios", "bloqueado", "INTEGER NOT NULL DEFAULT 0")

    # Migración 05: Reservas, pagos, cancelaciones, índice anti-doble reserva y backfill de precio
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reservas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            cancha_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'confirmada',
            nombre_reserva TEXT NOT NULL DEFAULT '',
            identificacion TEXT NOT NULL DEFAULT '',
            deporte_reserva TEXT NOT NULL DEFAULT '',
            modalidad_reserva TEXT NOT NULL DEFAULT '',
            origen TEXT NOT NULL DEFAULT 'web',
            estado_pago TEXT NOT NULL DEFAULT 'pendiente',
            monto_abonado INTEGER NOT NULL DEFAULT 0,
            precio_aplicado INTEGER NOT NULL DEFAULT 0,
            telefono_reserva TEXT NOT NULL DEFAULT '',
            cancelada_por_rol TEXT NOT NULL DEFAULT '',
            cancelada_por_id INTEGER,
            cancelada_en TEXT NOT NULL DEFAULT '',
            motivo_cancelacion TEXT NOT NULL DEFAULT '',
            reserva_fija_id INTEGER,
            recordatorio_enviado_en TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "reservas", "nombre_reserva", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "identificacion", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "deporte_reserva", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "modalidad_reserva", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "origen", "TEXT NOT NULL DEFAULT 'web'")
    _agregar_columna_si_falta(cursor, "reservas", "estado_pago", "TEXT NOT NULL DEFAULT 'pendiente'")
    _agregar_columna_si_falta(cursor, "reservas", "monto_abonado", "INTEGER NOT NULL DEFAULT 0")
    _agregar_columna_si_falta(cursor, "reservas", "precio_aplicado", "INTEGER NOT NULL DEFAULT 0")
    _agregar_columna_si_falta(cursor, "reservas", "telefono_reserva", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "cancelada_por_rol", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "cancelada_por_id", "INTEGER")
    _agregar_columna_si_falta(cursor, "reservas", "cancelada_en", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "motivo_cancelacion", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "reservas", "reserva_fija_id", "INTEGER")
    _agregar_columna_si_falta(cursor, "reservas", "recordatorio_enviado_en", "TEXT NOT NULL DEFAULT ''")

    # Índice único parcial: impide dos reservas activas en la misma cancha, fecha y hora
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_reservas_turno_activo
        ON reservas (cancha_id, fecha, hora)
        WHERE estado IN ('confirmada', 'pendiente')
    """)

    # Completar precio_aplicado en reservas antiguas que aún tengan 0
    cursor.execute("""
        UPDATE reservas
        SET precio_aplicado = COALESCE(
            (SELECT precio FROM canchas WHERE canchas.id = reservas.cancha_id),
            0
        )
        WHERE precio_aplicado = 0
    """)

    # Migración 06: Reservas fijas semanales y sus excepciones
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reservas_fijas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cancha_id INTEGER NOT NULL,
            dia_semana INTEGER NOT NULL,
            hora TEXT NOT NULL,
            nombre_cliente TEXT NOT NULL,
            telefono_cliente TEXT NOT NULL DEFAULT '',
            usuario_id INTEGER,
            deporte_reserva TEXT NOT NULL DEFAULT 'Fútbol',
            modalidad_reserva TEXT NOT NULL DEFAULT '',
            fecha_inicio TEXT NOT NULL,
            activa INTEGER NOT NULL DEFAULT 1,
            creada_en TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (cancha_id) REFERENCES canchas(id),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reservas_fijas_excepciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reserva_fija_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            motivo TEXT NOT NULL DEFAULT '',
            creada_en TEXT NOT NULL DEFAULT '',
            UNIQUE(reserva_fija_id, fecha),
            FOREIGN KEY (reserva_fija_id) REFERENCES reservas_fijas(id)
        )
    """)

    # Migración 07: Suscripciones de administradores (base técnica Plan Beta)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS suscripciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            administrador_id INTEGER NOT NULL UNIQUE,
            estado TEXT NOT NULL DEFAULT 'beta',
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT NOT NULL,
            FOREIGN KEY (administrador_id) REFERENCES usuarios(id)
        )
    """)

    # Migración 08: Equipos e integrantes
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS equipos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            categoria TEXT NOT NULL,
            tipo_futbol TEXT NOT NULL,
            capitan_id INTEGER NOT NULL,
            descripcion TEXT NOT NULL,
            deporte TEXT NOT NULL DEFAULT 'Fútbol',
            FOREIGN KEY (capitan_id) REFERENCES usuarios(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "equipos", "deporte", "TEXT NOT NULL DEFAULT 'Fútbol'")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS equipo_integrantes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipo_id INTEGER NOT NULL,
            nombre_integrante TEXT NOT NULL,
            posicion TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (equipo_id) REFERENCES equipos(id)
        )
    """)

    # Migración 09: Partidos, solicitudes y notificaciones
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS partidos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipo_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL,
            lugar TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            nivel TEXT NOT NULL DEFAULT 'Intermedio',
            deporte TEXT NOT NULL DEFAULT 'Fútbol',
            cancha_id INTEGER,
            FOREIGN KEY (equipo_id) REFERENCES equipos(id),
            FOREIGN KEY (cancha_id) REFERENCES canchas(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "partidos", "nivel", "TEXT NOT NULL DEFAULT 'Intermedio'")
    _agregar_columna_si_falta(cursor, "partidos", "deporte", "TEXT NOT NULL DEFAULT 'Fútbol'")
    _agregar_columna_si_falta(cursor, "partidos", "cancha_id", "INTEGER")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS solicitudes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partido_id INTEGER NOT NULL,
            equipo_id INTEGER NOT NULL,
            estado TEXT NOT NULL DEFAULT 'pendiente',
            FOREIGN KEY (partido_id) REFERENCES partidos(id),
            FOREIGN KEY (equipo_id) REFERENCES equipos(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notificaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            titulo TEXT NOT NULL,
            mensaje TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '/',
            tipo TEXT NOT NULL DEFAULT 'general',
            enviada INTEGER NOT NULL DEFAULT 0,
            creada_en TEXT NOT NULL,
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
        )
    """)

    # Migración 10: Suscripción Beta inicial para administradores sin registro previo
    hoy = hoy_colombia()
    fin_beta = (hoy + timedelta(days=30 * MESES_GRATIS_BETA)).isoformat()
    admins = cursor.execute("SELECT id FROM usuarios WHERE tipo_usuario = 'administrador'").fetchall()
    for adm in admins:
        cursor.execute(
            """
            INSERT OR IGNORE INTO suscripciones (administrador_id, estado, fecha_inicio, fecha_fin)
            VALUES (?, 'beta', ?, ?)
            """,
            (adm["id"], hoy.isoformat(), fin_beta),
        )

    # Migración 11: Negocios (marca) que agrupan varias canchas
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS negocios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            administrador_id INTEGER NOT NULL,
            nombre TEXT NOT NULL,
            slogan TEXT NOT NULL DEFAULT '',
            descripcion TEXT NOT NULL DEFAULT '',
            direccion TEXT NOT NULL,
            telefono TEXT NOT NULL DEFAULT '',
            logo TEXT NOT NULL DEFAULT '',
            color TEXT NOT NULL DEFAULT '#0066EE',
            creado_en TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (administrador_id) REFERENCES usuarios(id)
        )
    """)
    _agregar_columna_si_falta(cursor, "canchas", "negocio_id", "INTEGER REFERENCES negocios(id)")

    # Canchas existentes sin negocio: se agrupan por administrador + dirección (idempotente)
    huerfanas = cursor.execute(
        "SELECT id, nombre, direccion, telefono, administrador_id FROM canchas WHERE negocio_id IS NULL ORDER BY id ASC"
    ).fetchall()
    grupos = {}
    for cancha in huerfanas:
        clave = (cancha["administrador_id"], (cancha["direccion"] or "").strip().lower())
        grupos.setdefault(clave, []).append(cancha)
    for lista in grupos.values():
        base = lista[0]
        cursor.execute(
            """
            INSERT INTO negocios (administrador_id, nombre, direccion, telefono, creado_en)
            VALUES (?, ?, ?, ?, ?)
            """,
            (base["administrador_id"], base["nombre"], base["direccion"], base["telefono"] or "", ahora_colombia().isoformat()),
        )
        negocio_id = cursor.lastrowid
        ids = [c["id"] for c in lista]
        marcas = ",".join("?" for _ in ids)
        cursor.execute(f"UPDATE canchas SET negocio_id = ? WHERE id IN ({marcas})", [negocio_id] + ids)

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_canchas_negocio ON canchas (negocio_id)")

    # Migración 12: campos visuales, de contacto, horario y estado del Negocio + cancha activa.
    # Migración segura: ALTER TABLE con try/except para no borrar datos existentes ni fallar si ya existen.
    _nuevas_columnas_negocio = [
        ("portada", "TEXT NOT NULL DEFAULT ''"),
        ("ciudad", "TEXT NOT NULL DEFAULT ''"),
        ("maps_url", "TEXT NOT NULL DEFAULT ''"),
        ("hora_apertura", "TEXT NOT NULL DEFAULT ''"),
        ("hora_cierre", "TEXT NOT NULL DEFAULT ''"),
        ("activo", "INTEGER NOT NULL DEFAULT 1"),
    ]
    for _col, _ddl in _nuevas_columnas_negocio:
        try:
            _agregar_columna_si_falta(cursor, "negocios", _col, _ddl)
        except Exception:
            pass
    try:
        _agregar_columna_si_falta(cursor, "canchas", "activa", "INTEGER NOT NULL DEFAULT 1")
    except Exception:
        pass

    # Migración 13: doble tarifa horaria en Cancha (franja 1 base + franja 2 opcional) dentro del horario maestro del Negocio.
    _nuevas_columnas_cancha = [
        ("franja1_inicio", "TEXT NOT NULL DEFAULT ''"),
        ("franja1_fin", "TEXT NOT NULL DEFAULT ''"),
        ("franja2_inicio", "TEXT NOT NULL DEFAULT ''"),
        ("franja2_fin", "TEXT NOT NULL DEFAULT ''"),
        ("precio_hora_2", "INTEGER NOT NULL DEFAULT 0"),
    ]
    for _col, _ddl in _nuevas_columnas_cancha:
        try:
            _agregar_columna_si_falta(cursor, "canchas", _col, _ddl)
        except Exception:
            pass

    # Migración 14 (Fase 2): clientes propios por negocio + campos de reserva + puntos + mapa
    _nuevas_columnas_negocio_f2 = [
        ("latitud", "REAL"),
        ("longitud", "REAL"),
        ("puntos_activo", "INTEGER NOT NULL DEFAULT 0"),
        ("horas_meta_premio", "INTEGER NOT NULL DEFAULT 10"),
        ("descripcion_premio", "TEXT NOT NULL DEFAULT ''"),
    ]
    for _col, _ddl in _nuevas_columnas_negocio_f2:
        try:
            _agregar_columna_si_falta(cursor, "negocios", _col, _ddl)
        except Exception:
            pass
    _nuevas_columnas_reserva_f2 = [
        ("cliente_id", "INTEGER REFERENCES clientes_negocio(id)"),
        ("cliente_nombre", "TEXT NOT NULL DEFAULT ''"),
        ("cliente_telefono", "TEXT NOT NULL DEFAULT ''"),
        ("es_bloqueo", "INTEGER NOT NULL DEFAULT 0"),
        ("motivo_bloqueo", "TEXT NOT NULL DEFAULT ''"),
        ("grupo_recurrente_id", "TEXT"),
        ("confirmada_por_dueno", "INTEGER NOT NULL DEFAULT 0"),
    ]
    for _col, _ddl in _nuevas_columnas_reserva_f2:
        try:
            _agregar_columna_si_falta(cursor, "reservas", _col, _ddl)
        except Exception:
            pass
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS clientes_negocio (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                negocio_id INTEGER NOT NULL,
                nombre TEXT NOT NULL,
                telefono TEXT NOT NULL DEFAULT '',
                notas TEXT NOT NULL DEFAULT '',
                usuario_id INTEGER,
                horas_acumuladas REAL NOT NULL DEFAULT 0,
                premios_reclamados INTEGER NOT NULL DEFAULT 0,
                fecha_creacion TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (negocio_id) REFERENCES negocios(id),
                FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_clientes_negocio ON clientes_negocio (negocio_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_clientes_negocio_tel ON clientes_negocio (negocio_id, telefono)")
    except Exception:
        pass

    # Migración 14 (Fase 2): clientes propios por negocio + campos de reserva + puntos + mapa
    _nuevas_columnas_negocio_f2 = [
        ("latitud", "REAL"),
        ("longitud", "REAL"),
        ("puntos_activo", "INTEGER NOT NULL DEFAULT 0"),
        ("horas_meta_premio", "INTEGER NOT NULL DEFAULT 10"),
        ("descripcion_premio", "TEXT NOT NULL DEFAULT ''"),
    ]
    for _col, _ddl in _nuevas_columnas_negocio_f2:
        try:
            _agregar_columna_si_falta(cursor, "negocios", _col, _ddl)
        except Exception:
            pass
    _nuevas_columnas_reserva_f2 = [
        ("cliente_id", "INTEGER REFERENCES clientes_negocio(id)"),
        ("cliente_nombre", "TEXT NOT NULL DEFAULT ''"),
        ("cliente_telefono", "TEXT NOT NULL DEFAULT ''"),
        ("es_bloqueo", "INTEGER NOT NULL DEFAULT 0"),
        ("motivo_bloqueo", "TEXT NOT NULL DEFAULT ''"),
        ("grupo_recurrente_id", "TEXT"),
    ]
    for _col, _ddl in _nuevas_columnas_reserva_f2:
        try:
            _agregar_columna_si_falta(cursor, "reservas", _col, _ddl)
        except Exception:
            pass
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS clientes_negocio (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                negocio_id INTEGER NOT NULL,
                nombre TEXT NOT NULL,
                telefono TEXT NOT NULL DEFAULT '',
                notas TEXT NOT NULL DEFAULT '',
                usuario_id INTEGER,
                horas_acumuladas REAL NOT NULL DEFAULT 0,
                premios_reclamados INTEGER NOT NULL DEFAULT 0,
                fecha_creacion TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (negocio_id) REFERENCES negocios(id),
                FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_clientes_negocio ON clientes_negocio (negocio_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_clientes_negocio_tel ON clientes_negocio (negocio_id, telefono)")
    except Exception:
        pass

    # Migración 15 (Fase 3 / Fase 6): galería de múltiples fotos por cancha (CanchaFoto).
    # La foto principal sigue viviendo en canchas.imagen para compatibilidad con el resto de la app.
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cancha_fotos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cancha_id INTEGER NOT NULL,
                ruta_foto TEXT NOT NULL,
                orden INTEGER NOT NULL DEFAULT 0,
                creado_en TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (cancha_id) REFERENCES canchas(id) ON DELETE CASCADE
            )
        """)
        # Migración segura para bases creadas antes de la Fase 6: agrega creado_en sin perder fotos.
        _agregar_columna_si_falta(cursor, "cancha_fotos", "creado_en", "TEXT NOT NULL DEFAULT ''")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cancha_fotos ON cancha_fotos (cancha_id, orden)")
    except Exception:
        pass

    # Migración 16 (Fase 4): pagos mixtos, inasistencias/red flag y cuentas de empleado.
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reserva_pagos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reserva_id INTEGER NOT NULL,
                monto INTEGER NOT NULL DEFAULT 0,
                metodo_pago TEXT NOT NULL DEFAULT 'Efectivo',
                concepto TEXT NOT NULL DEFAULT '',
                fecha_registro TEXT NOT NULL DEFAULT '',
                registrado_por INTEGER,
                FOREIGN KEY (reserva_id) REFERENCES reservas(id) ON DELETE CASCADE,
                FOREIGN KEY (registrado_por) REFERENCES usuarios(id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_reserva_pagos_reserva ON reserva_pagos (reserva_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_reserva_pagos_fecha ON reserva_pagos (fecha_registro)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_reserva_pagos_metodo ON reserva_pagos (metodo_pago)")
    except Exception:
        pass

    for _tabla, _columnas in (
        ("clientes_negocio", [
            ("inasistencias", "INTEGER NOT NULL DEFAULT 0"),
            ("red_flag", "INTEGER NOT NULL DEFAULT 0"),
        ]),
        ("usuarios", [
            ("negocio_id", "INTEGER REFERENCES negocios(id)"),
            ("activo", "INTEGER NOT NULL DEFAULT 1"),
        ]),
        ("reservas", [
            ("metodo_pago", "TEXT NOT NULL DEFAULT ''"),
        ]),
    ):
        for _col, _ddl in _columnas:
            try:
                _agregar_columna_si_falta(cursor, _tabla, _col, _ddl)
            except Exception:
                pass

    # Historial intacto: los abonos/pagos anteriores a la Fase 4 se migran como movimientos.
    # Si desconocen el método original se marcan como "No especificado" (no se inventa un método).
    try:
        cursor.execute(
            """
            INSERT INTO reserva_pagos (reserva_id, monto, metodo_pago, concepto, fecha_registro, registrado_por)
            SELECT r.id,
                   CASE
                       WHEN r.estado_pago = 'pagado' AND COALESCE(r.precio_aplicado, 0) > 0
                       THEN r.precio_aplicado
                       ELSE COALESCE(r.monto_abonado, 0)
                   END,
                   ?,
                   CASE
                       WHEN r.estado_pago = 'pagado' AND COALESCE(r.precio_aplicado, 0) > 0
                       THEN 'Pago total (migrado)'
                       ELSE 'Abono (migrado)'
                   END,
                   r.fecha || ' ' || r.hora || ':00',
                   r.usuario_id
            FROM reservas r
            WHERE NOT EXISTS (SELECT 1 FROM reserva_pagos rp WHERE rp.reserva_id = r.id)
              AND (
                    (r.estado_pago = 'pagado' AND COALESCE(r.precio_aplicado, 0) > 0)
                    OR COALESCE(r.monto_abonado, 0) > 0
              )
            """,
            (METODO_PAGO_HISTORICO,),
        )
    except Exception:
        pass

    # Migración 17 (Lista #6): calificaciones de servicio por reserva (una por reserva).
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS calificaciones_cancha (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reserva_id INTEGER NOT NULL UNIQUE,
                cancha_id INTEGER NOT NULL,
                negocio_id INTEGER,
                usuario_id INTEGER NOT NULL,
                estrellas INTEGER NOT NULL CHECK (estrellas BETWEEN 1 AND 5),
                comentario TEXT NOT NULL DEFAULT '',
                creado_en TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (reserva_id) REFERENCES reservas(id) ON DELETE CASCADE,
                FOREIGN KEY (cancha_id) REFERENCES canchas(id) ON DELETE CASCADE,
                FOREIGN KEY (negocio_id) REFERENCES negocios(id) ON DELETE SET NULL,
                FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_calif_cancha ON calificaciones_cancha (cancha_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_calif_negocio ON calificaciones_cancha (negocio_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_calif_usuario ON calificaciones_cancha (usuario_id)"
        )
    except Exception:
        pass

    conexion.commit()
    conexion.close()
