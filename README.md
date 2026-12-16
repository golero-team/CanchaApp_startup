# Ready Match

Aplicación Flask para reservar canchas sintéticas, organizar equipos amateur y
gestionar la agenda de cada negocio.

```powershell
python -m pip install -r requirements.txt
python -m flask --app app db-upgrade
python app.py
```

- Arquitectura, pruebas, migración a Supabase y despliegue: [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md)
- Sistema visual, temas y accesibilidad: [docs/DISENO.md](docs/DISENO.md)
- La configuración local se toma de `CanchaApp/.env` (ver `CanchaApp/.env.example`).
- Pruebas: `python -m pytest -q` (SQLite) o con `TEST_DATABASE_URL` para PostgreSQL.
