<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="CanchaApp/static/imagenes/logo_golero_claro.png">
    <img src="CanchaApp/static/imagenes/logo_golero_oscuro.png" width="280" alt="Golero">
  </picture>
</p>

<p align="center">
  Reserva de canchas, organización de equipos y búsqueda de rivales para fútbol,
  microfútbol, baloncesto y voleibol.
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="Flask 3" src="https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?logo=postgresql&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-desarrollo-003B57?logo=sqlite&logoColor=white">
  <img alt="PWA" src="https://img.shields.io/badge/PWA-instalable-5A0FC8?logo=pwa&logoColor=white">
</p>

## Demostración

<a href="docs/media/golero-demo.mp4">
  <img src="docs/media/golero-demo-poster.jpg" alt="Recorrido por Golero" width="760">
</a>

_Recorrido de 18 segundos por el inicio, el buscador de canchas, las reservas,
los partidos y el perfil, en tema oscuro._

[▶ Reproducir el video](docs/media/golero-demo.mp4)

## ¿Qué es Golero?

Golero es una aplicación web (PWA instalable) que conecta a jugadores con los
complejos deportivos de su ciudad. Reúne en un mismo lugar el catálogo de
canchas, la agenda de turnos de cada negocio, los equipos y reservas del
jugador, y un tablero público para conseguir rival.

| Rol | Qué puede hacer |
| --- | --- |
| **Jugador** | Buscar canchas por deporte, reservar su turno, gestionar equipos y reservas, publicar retos y postularse como rival, instalar la app y recibir avisos. |
| **Negocio** | Publicar el complejo y sus canchas con fotos, tarifas y horarios, llevar la agenda y los pagos, atender clientes y recordatorios, y descargar reportes de ganancias. |

## Funcionalidades

**Jugadores**

- Catálogo por deporte con búsqueda, filtros por modalidad y canchas favoritas.
- Reserva por franja horaria con tarifa por cancha, resumen del cobro y
  comprobante listo para enviar por WhatsApp.
- Mis reservas: próximos partidos, cancelación y calificación del complejo.
- Equipos con capitanes e integrantes.
- Partidos: publicar un reto, explorar los de otros equipos y aceptar
  solicitudes de rival.

**Negocios**

- Agenda del día: crear reservas, confirmar, registrar pagos, marcar
  inasistencias y bloquear turnos o rangos completos.
- Canchas con fotos, tarifas por franja y horario de atención, además de
  reservas fijas recurrentes.
- Clientes del negocio y recordatorios con enlace directo a WhatsApp.
- Reportes de ganancias por periodo, exportables a Excel y PDF.
- Página pública del complejo con portada, fotos, ubicación en el mapa y acceso
  directo a la reserva.

**Plataforma**

- Autenticación con roles, registro de administradores mediante código y
  recuperación de contraseña por correo.
- PWA instalable con service worker y notificaciones del navegador.
- Tema claro y oscuro, diseño adaptable a móvil y navegación con teclado.
- Reservas concurrentes seguras: un turno solo admite una reserva activa.

## Stack

| Capa | Tecnología |
| --- | --- |
| Lenguaje | Python 3.11+ |
| Web | Flask 3 con blueprints por dominio y plantillas Jinja2 |
| Datos | SQLAlchemy 2 + Alembic; SQLite en desarrollo y PostgreSQL (Supabase) en producción |
| Interfaz | HTML semántico, CSS propio y JavaScript vanilla |
| Reportes | openpyxl (Excel) y ReportLab (PDF) |
| Servidor | Waitress (WSGI) |

## Abrir Golero en Windows (sin consola)

1. Haz doble clic en **`Golero.bat`**. La primera vez instala lo necesario (tarda unos minutos).
2. El servidor queda encendido en segundo plano y el navegador se abre solo en http://127.0.0.1:5000.
3. `index.html` (en la raíz) te lleva a la app si ya está encendida; si no, te pide abrir `Golero.bat`.
4. Para apagarlo, doble clic en **`Detener_Golero.bat`**. Si algo falla, mira `golero-error.log`.

## Puesta en marcha

```powershell
# 1. Dependencias
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# 2. Configuración local
Copy-Item CanchaApp\.env.example CanchaApp\.env
#    edita SECRET_KEY, CODIGO_ADMIN_RM y, si aplica, DATABASE_URL y el correo

# 3. Esquema y arranque
python -m flask --app app db-upgrade
python app.py
```

La aplicación queda disponible en `http://127.0.0.1:5000`. `db-upgrade` solo
aplica las migraciones pendientes, así que se puede repetir sin riesgo.

## Configuración

| Variable | Uso |
| --- | --- |
| `SECRET_KEY` | Firma de sesiones y CSRF. Obligatoria en producción. |
| `CODIGO_ADMIN_RM` | Código que se solicita al registrar una cuenta de administrador de negocio. |
| `DATABASE_URL` | Cadena de SQLAlchemy. Sin ella se usa SQLite en `CanchaApp/canchaapp.db`. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | Conexiones del pool por proceso (5 + 5 por defecto). |
| `SESSION_COOKIE_SECURE` | `1` cuando la app se sirve por HTTPS. |
| `CORREO_APP` / `CLAVE_CORREO_APP` | Remitente de Gmail y contraseña de aplicación para la recuperación de contraseña. |
| `FLASK_DEBUG` | `1` para el servidor de desarrollo con recarga automática. |

## Publicar en Render

`render.yaml` deja todo listo para el plan gratis de Render: en render.com,
**New > Blueprint**, se elige este repositorio y se escribe `DATABASE_URL`
(Session pooler de Supabase). Render genera `SECRET_KEY`, aplica las migraciones
al arrancar y vuelve a publicar en cada merge a `main`.

Las fotos que suben los negocios se guardan en el disco del servidor, que en el
plan gratis se borra en cada despliegue.

## Pruebas

```powershell
python -m pytest -q          # suite completa sobre SQLite
python -m ruff check .       # errores estáticos y estilo

# La misma suite contra PostgreSQL
$env:TEST_DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:5432/postgres"
python -m pytest -q
```

## Estructura

```text
Golero.bat              Doble clic: arranca el servidor escondido y abre el navegador
index.html              Acceso rápido a la app si ya está encendida
app.py                  Punto de entrada (python app.py / app:app para WSGI)
CanchaApp/
  routes/               HTTP por pantalla (admin/ separado por dominio)
  services/             Reglas de reservas, catálogo y tarifas
  db/                   Conexión, motor SQLAlchemy y acceso a datos
  templates/            Vistas Jinja2
  static/               CSS, JavaScript, PWA e imágenes
migrations/             Migraciones de Alembic
tests/                  Flujos, concurrencia y pruebas de carga
docs/                   Arquitectura, diseño y material de demostración
```

## Documentación

- [Arquitectura, concurrencia, migración a Supabase y despliegue](docs/ARQUITECTURA.md)
- [Sistema visual, temas y accesibilidad](docs/DISENO.md)
- [Plantilla de variables de entorno](CanchaApp/.env.example)
