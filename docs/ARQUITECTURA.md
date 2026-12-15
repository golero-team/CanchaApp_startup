# Arquitectura y operación de Ready Match

## Estructura

```text
app.py                     Punto de entrada (python app.py / app:app para WSGI)
CanchaApp/
  __init__.py              create_app(): sin conexiones ni migraciones al importar
  cli.py                   db-upgrade, db-check, importar-sqlite, actualizar-coordenadas
  config.py                Catálogos y reglas de negocio
  routes/                  HTTP por pantalla (admin/ dividido por dominio)
  services/                Reservas, catálogo y tarifas
  repositories/            Consultas compartidas y carga por lotes
  db/
    engine.py              Motor SQLAlchemy y pool
    connection.py          obtener_conexion() compatible con los repositorios
    adapter.py             SQL histórico '?' y lastrowid sobre SQLAlchemy
    canchas/               Catálogo, agenda, reservas, pagos, tarifas
migrations/                Alembic (0001 esquema, 0002 índices, 0003 RLS)
  legacy_sqlite.py         Esquema histórico congelado, solo para 0001
tests/                     Pruebas de flujos y concurrencia
```

Las rutas conservan los mismos endpoints, métodos y nombres de blueprint. Las
plantillas no cambiaron.

## Comandos

```powershell
python -m pip install -r requirements.txt
python -m flask --app app db-upgrade       # crear/actualizar esquema
python -m flask --app app db-check         # conexión y revisión actual
python app.py                              # desarrollo
python -m waitress --listen=0.0.0.0:8000 app:app   # producción Windows
python -m pytest -q                        # SQLite
$env:TEST_DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:5432/postgres"; python -m pytest -q
```

`db-upgrade` es seguro: Alembic solo aplica revisiones pendientes y las
migraciones no borran tablas ni columnas.

## Concurrencia

- Las reservas por cancha se serializan con `BEGIN IMMEDIATE` (SQLite) o un
  bloqueo por cancha (PostgreSQL). Dos peticiones simultáneas no pueden crear
  dos reservas activas en el mismo turno; el índice único parcial es la red de
  seguridad final.
- Bloqueo de turno y reserva usan el mismo bloqueo por cancha.
- Aceptar duelos, bloqueos de rango y operaciones multirrecurso toman un bloqueo
  global compartido, por lo que no se cruzan con reservas de canchas distintas.
- El pool por proceso es 5 + 5 conexiones. Con 1 proceso, 160 usuarios
  navegando comparten esas conexiones; las consultas son cortas y no se abre una
  conexión por visitante.
- En PostgreSQL, el modo pooler `transaction` (puerto 6543) desactiva
  sentencias preparadas automáticamente en `engine.py`.

## Migrar a Supabase

1. Crear proyecto en <https://supabase.com> y elegir región cercana al servidor
   Flask. Para el piloto sirve el plan Free; un proyecto inactivo se pausa.
2. En **Connect** copiar la cadena **Session pooler** (IPv4, puerto 5432).
   Sustituir `[YOUR-DATABASE-PASSWORD]`. No pegar credenciales en Git.
3. En el servidor definir `DATABASE_URL` como en `.env.example` y
   `SESSION_COOKIE_SECURE=1` al usar HTTPS.
4. Ejecutar `python -m flask --app app db-upgrade`. La revisión `0003` habilita
   RLS en las 20 tablas: la Data API pública no puede leerlas sin políticas.
   Flask accede como `postgres`, que conserva acceso administrativo.
5. Si existen datos en SQLite, importar una **copia**:
   ```powershell
   python -m flask --app app importar-sqlite C:\ruta\canchaapp.db
   ```
   La importación exige destino vacío, comprueba integridad y referencias,
   compara conteos por tabla y ajusta las secuencias.
6. Comprobar `python -m flask --app app db-check` y abrir la página.
7. Para fotografías nuevas, migrar después a Supabase Storage mediante una
   interfaz de almacenamiento; las rutas actuales en `static/imagenes` siguen
   funcionando.

## Antes de producción

- Copias de seguridad: `.db` con `backups/` o respaldos diarios de Supabase.
- HTTPS obligatorio y `SESSION_COOKIE_SECURE=1`.
- Un solo proceso `waitress` con varios hilos evita duplicar pools; si se usan
  varios procesos, dimensionar `DB_POOL_SIZE` según las conexiones del plan.
- Ejecutar `tests/load/locustfile.py` contra el despliegue real antes de abrir.
