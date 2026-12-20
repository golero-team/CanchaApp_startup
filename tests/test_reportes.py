"""Reportes: vendido por fecha de reserva, caja por fecha de pago, gastos, cartera, períodos y exportes."""

import io
from datetime import date, datetime

from openpyxl import load_workbook

from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.gastos import obtener_gastos, registrar_gasto
from CanchaApp.db.reportes import (
    comparar,
    obtener_cartera,
    obtener_reporte,
    rango_periodo,
    texto_whatsapp,
)


def _sql(app, consulta, params=()):
    with app.app_context():
        c = obtener_conexion()
        cur = c.execute(consulta, params)
        c.commit()
        nuevo = getattr(cur, "lastrowid", None)
        c.close()
        return nuevo


def _reserva(app, fecha, hora="18:00", precio=100000, estado="confirmada", estado_pago="pendiente",
             cliente="Ana", cancha_id=1, es_bloqueo=0):
    _sql(app,
         "INSERT INTO reservas (usuario_id, cancha_id, fecha, hora, estado, estado_pago, precio_aplicado, "
         "nombre_reserva, es_bloqueo) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
         (cancha_id, fecha, hora, estado, estado_pago, precio, cliente, es_bloqueo))
    with app.app_context():
        c = obtener_conexion()
        rid = c.execute("SELECT MAX(id) FROM reservas").fetchone()[0]
        c.close()
    return rid


def _pago(app, reserva_id, monto, fecha_registro, metodo="Efectivo", tipo="pago"):
    _sql(app,
         "INSERT INTO reserva_pagos (reserva_id, monto, metodo_pago, concepto, fecha_registro, tipo_movimiento) "
         "VALUES (?, ?, ?, 'x', ?, ?)",
         (reserva_id, monto, metodo, fecha_registro, tipo))


def _cliente(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def _dueno(app):
    return _cliente(app, usuario_id=1, tipo_usuario="administrador", usuario_nombre="Dueño")


# ---------------------------------------------------------------- períodos

def test_rango_periodo_mes_anio_y_rango():
    hoy = date(2026, 1, 15)
    r = rango_periodo("mes", "2026-01", hoy=hoy)
    assert (r["desde"], r["hasta"], r["agrupar"]) == ("2026-01-01", "2026-01-31", "dia")
    assert (r["anterior"]["desde"], r["anterior"]["hasta"]) == ("2025-12-01", "2025-12-31")

    r = rango_periodo("mes", "2024-02", hoy=hoy)
    assert r["hasta"] == "2024-02-29"

    r = rango_periodo("anio", "2025", hoy=hoy)
    assert (r["desde"], r["hasta"], r["agrupar"]) == ("2025-01-01", "2025-12-31", "mes")
    assert r["anterior"]["desde"] == "2024-01-01"

    # Rango invertido se ordena; el anterior tiene el mismo largo.
    r = rango_periodo("rango", desde="2026-01-10", hasta="2026-01-01", hoy=hoy)
    assert (r["desde"], r["hasta"]) == ("2026-01-01", "2026-01-10")
    assert (r["anterior"]["desde"], r["anterior"]["hasta"]) == ("2025-12-22", "2025-12-31")

    # Valores raros caen al mes de hoy.
    r = rango_periodo("cualquiera", "basura", hoy=hoy)
    assert (r["modo"], r["desde"]) == ("mes", "2026-01-01")


# ---------------------------------------------------------------- vendido vs caja

def test_abono_de_hoy_para_reserva_futura_entra_en_la_caja_de_hoy(app):
    """Lo vendido va por fecha de reserva; la caja, por fecha del pago."""
    rid = _reserva(app, "2099-02-05", estado_pago="abonado")
    _pago(app, rid, 30000, "2099-01-20T10:00:00", "Nequi")

    with app.app_context():
        enero = obtener_reporte(1, "2099-01-01", "2099-01-31")
        febrero = obtener_reporte(1, "2099-02-01", "2099-02-28")

    assert enero["total_alquileres"] == 0
    assert enero["caja"]["ingresos"] == 30000
    # Los pagos viejos con Nequi se muestran como Transferencia.
    assert {m["metodo"]: m["total"] for m in enero["desglose_metodos"]}["Transferencia"] == 30000
    assert next(x for x in enero["serie"] if x["clave"] == "2099-01-20")["ingresos"] == 30000

    assert febrero["total_alquileres"] == 1
    assert febrero["total_ingresos"] == 100000
    assert febrero["total_cobrado"] == 30000
    assert febrero["total_pendiente"] == 70000
    assert febrero["caja"]["ingresos"] == 0


def test_devoluciones_gastos_y_caja_neta(app):
    rid = _reserva(app, "2099-03-10", estado_pago="pagado")
    _pago(app, rid, 100000, "2099-03-10T18:00:00")
    otra = _reserva(app, "2099-03-11", hora="19:00", estado="cancelada")
    _pago(app, otra, 20000, "2099-03-09T09:00:00", "Daviplata")
    _pago(app, otra, -20000, "2099-03-11T09:00:00", "Daviplata", tipo="devolucion")
    with app.app_context():
        ok, _ = registrar_gasto(1, "2099-03-10", "Arbitraje", "25.000", "Efectivo", negocio_id=1)
        assert ok
        r = obtener_reporte(1, "2099-03-01", "2099-03-31")
        solo_cancha = obtener_reporte(1, "2099-03-01", "2099-03-31", cancha_id=1)

    assert r["total_canceladas"] == 1
    assert r["caja"]["ingresos"] == 120000
    assert r["caja"]["devoluciones"] == 20000
    assert r["caja"]["gastos"] == 25000
    assert r["caja"]["neta"] == 75000
    assert r["mejor"]["clave"] == "2099-03-10"
    # Con filtro de cancha no se restan gastos.
    assert solo_cancha["caja"]["gastos"] is None
    assert solo_cancha["caja"]["neta"] == 100000


def test_pagos_viejos_sin_movimientos_y_bloqueos(app):
    _reserva(app, "2099-04-02", estado_pago="pagado", precio=80000)
    _reserva(app, "2099-04-03", precio=90000, es_bloqueo=1)
    with app.app_context():
        r = obtener_reporte(1, "2099-04-01", "2099-04-30")
    assert r["total_alquileres"] == 1  # el bloqueo no es una venta
    assert r["total_cobrado"] == 80000
    assert r["caja"]["historico"] == 80000
    assert {m["metodo"]: m["total"] for m in r["desglose_metodos"]}["No especificado"] == 80000


def test_filtro_de_negocio_y_por_cancha(app):
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion) VALUES (1,'Sede Norte','Calle 1')")
    _sql(app, "INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
              "VALUES ('Norte 1','Calle 1',50000,'Fútbol 5','imagenes/cancha1.jpg',1,2)")
    _reserva(app, "2099-05-01", precio=100000)
    _reserva(app, "2099-05-01", precio=50000, cancha_id=2)
    with app.app_context():
        todo = obtener_reporte(1, "2099-05-01", "2099-05-31")
        norte = obtener_reporte(1, "2099-05-01", "2099-05-31", negocio_id=2)
    assert todo["total_ingresos"] == 150000
    assert len(todo["por_cancha"]) == 2
    assert norte["total_ingresos"] == 50000
    assert [c["cancha_id"] for c in norte["por_cancha"]] == [2]


def test_cartera_solo_turnos_jugados_con_saldo(app):
    _reserva(app, "2099-06-01", precio=100000, cliente="Pedro")          # debe 100.000
    abonada = _reserva(app, "2099-06-02", precio=100000, cliente="pedro ", estado_pago="abonado")
    _pago(app, abonada, 40000, "2099-06-02T10:00:00")                     # debe 60.000
    _reserva(app, "2099-06-03", precio=100000, cliente="Luz", estado_pago="pagado")  # pagada
    _reserva(app, "2099-06-20", precio=100000, cliente="Futuro")          # todavía no se juega
    _reserva(app, "2099-06-04", precio=100000, cliente="Cancelado", estado="cancelada")
    with app.app_context():
        cartera = obtener_cartera(1, datetime(2099, 6, 10, 12, 0))
    assert cartera["total"] == 160000
    assert cartera["n_clientes"] == 1
    assert cartera["clientes"][0]["saldo"] == 160000
    assert cartera["clientes"][0]["desde"] == "2099-06-01"
    assert cartera["n_turnos"] == 2


def test_comparacion_y_texto_whatsapp(app):
    rid = _reserva(app, "2099-07-05", estado_pago="pagado")
    _pago(app, rid, 100000, "2099-07-05T20:00:00")
    _reserva(app, "2099-06-05", precio=50000)
    with app.app_context():
        actual = obtener_reporte(1, "2099-07-01", "2099-07-31")
        anterior = obtener_reporte(1, "2099-06-01", "2099-06-30")
    filas = {c["nombre"]: c for c in comparar(actual, anterior)}
    assert filas["Vendido"]["variacion"] == 100
    assert filas["Ingresos en caja"]["variacion"] is None  # antes no hubo ingresos
    texto = texto_whatsapp(actual, "Julio 2099", "Negocio de prueba")
    assert "*Caja neta: $100.000*" in texto
    assert "Efectivo: $100.000" in texto


# ---------------------------------------------------------------- pantallas y exportes

def test_pantalla_de_reportes_en_todos_los_modos(app):
    client = _dueno(app)
    for params in ("modo=dia&periodo=2099-01-01", "modo=mes&periodo=2099-01", "modo=anio&periodo=2099",
                   "modo=rango&desde=2099-01-01&hasta=2099-03-31", "modo=x&negocio_id=999&cancha_id=abc"):
        respuesta = client.get("/administrador/reportes?" + params)
        assert respuesta.status_code == 200, params
        assert "Caja del período".encode() in respuesta.data
        assert "Enviar por WhatsApp".encode() in respuesta.data


def test_excel_y_pdf_usan_los_mismos_filtros_que_la_pantalla(app):
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion) VALUES (1,'Sede Norte','Calle 1')")
    _sql(app, "INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
              "VALUES ('Norte 1','Calle 1',50000,'Fútbol 5','imagenes/cancha1.jpg',1,2)")
    _reserva(app, "2099-05-01", precio=100000)
    _reserva(app, "2099-05-01", hora="20:00", precio=50000, cancha_id=2)
    for i in range(70):  # el PDF ya no corta en 60 reservas
        _reserva(app, "2099-05-%02d" % (2 + i // 14), hora="%02d:00" % (7 + i % 14), precio=1000)
    client = _dueno(app)

    excel = client.get("/administrador/reportes/exportar.xlsx?modo=mes&periodo=2099-05&negocio_id=2")
    assert excel.status_code == 200
    libro = load_workbook(io.BytesIO(excel.data))
    assert libro.sheetnames == ["Resumen", "Por día", "Por cancha", "Por cliente", "Reservas", "Gastos",
                                "Cartera", "Ocupación por hora", "Horas muertas"]
    resumen = {fila[0]: fila[1] for fila in libro["Resumen"].iter_rows(values_only=True) if fila and fila[0]}
    assert resumen["Vendido (total generado)"] == 50000  # solo la sede Norte
    assert libro["Reservas"].max_row == 5  # título, subtítulo, vacío, encabezado y 1 reserva

    pdf = client.get("/administrador/reportes/exportar.pdf?modo=rango&desde=2099-05-01&hasta=2099-05-31")
    assert pdf.status_code == 200
    assert pdf.data.startswith(b"%PDF")
    assert pdf.headers["Content-Disposition"].endswith("golero_reporte_2099-05-01_a_2099-05-31.pdf")


def test_gastos_desde_el_cierre_de_caja(app):
    client = _dueno(app)
    r = client.post("/administrador/gastos", data={
        "csrf_token": "t", "fecha": "2099-08-01", "concepto": "Luz", "monto": "45000", "metodo_pago": "Tarjeta",
        "negocio_id": "1",
    })
    assert r.status_code == 302
    with app.app_context():
        gastos = obtener_gastos(1, "2099-08-01", "2099-08-01")
    assert [(g["concepto"], g["monto"], g["metodo"]) for g in gastos] == [("Luz", 45000, "Tarjeta")]

    pagina = client.get("/administrador/caja?fecha=2099-08-01")
    assert pagina.status_code == 200
    assert "Gastos del día".encode() in pagina.data
    assert "Cierre para WhatsApp".encode() in pagina.data

    # Un monto inválido no se guarda.
    client.post("/administrador/gastos", data={"csrf_token": "t", "fecha": "2099-08-01", "concepto": "X",
                                                "monto": "-5"})
    # Otro dueño no puede usar un negocio ajeno ni borrar el gasto.
    otro = _cliente(app, usuario_id=3, tipo_usuario="administrador")
    otro.post("/administrador/gastos", data={"csrf_token": "t", "concepto": "Robo", "monto": "1000", "negocio_id": "1"})
    otro.post(f"/administrador/gastos/{gastos[0]['id']}/eliminar", data={"csrf_token": "t"})
    with app.app_context():
        assert len(obtener_gastos(1, "2099-08-01", "2099-08-01")) == 1
        c = obtener_conexion()
        assert c.execute("SELECT COUNT(*) FROM gastos").fetchone()[0] == 1
        c.close()

    client.post(f"/administrador/gastos/{gastos[0]['id']}/eliminar", data={"csrf_token": "t"})
    with app.app_context():
        assert obtener_gastos(1, "2099-08-01", "2099-08-01") == []


def test_metodos_de_pago_actuales_y_anteriores(app):
    from CanchaApp.config import METODOS_PAGO, metodo_pago_normalizado
    from CanchaApp.db.caja import obtener_cierre_caja

    assert METODOS_PAGO == ["Efectivo", "Transferencia", "Tarjeta"]
    assert [metodo_pago_normalizado(m) for m in ("Nequi", "Daviplata", "Tarjeta", "", "Bitcoin")] == [
        "Transferencia", "Transferencia", "Tarjeta", "No especificado", "No especificado"]

    rid = _reserva(app, "2099-09-01", estado_pago="pagado")
    _pago(app, rid, 40000, "2099-09-01T10:00:00", "Nequi")
    _pago(app, rid, 30000, "2099-09-01T11:00:00", "Daviplata")
    _pago(app, rid, 30000, "2099-09-01T12:00:00", "Tarjeta")
    with app.app_context():
        r = obtener_reporte(1, "2099-09-01", "2099-09-30")
        caja = obtener_cierre_caja(1, "2099-09-01")
        c = obtener_conexion()
        guardados = sorted(f[0] for f in c.execute("SELECT metodo_pago FROM reserva_pagos").fetchall())
        c.close()
    assert [(m["metodo"], m["total"]) for m in r["desglose_metodos"]] == [
        ("Efectivo", 0), ("Transferencia", 70000), ("Tarjeta", 30000)]
    assert [(m["metodo"], m["total"]) for m in caja["por_metodo"]] == [
        ("Efectivo", 0), ("Transferencia", 70000), ("Tarjeta", 30000)]
    # Lo guardado no se toca.
    assert guardados == ["Daviplata", "Nequi", "Tarjeta"]

    # En la agenda solo se ofrecen los tres métodos.
    pagina = _dueno(app).get("/administrador?cancha_id=1")
    assert pagina.status_code == 200
    assert b"Nequi" not in pagina.data and b"Daviplata" not in pagina.data


def test_graficos_de_ventas(app):
    from CanchaApp.db.reportes import grafico_ventas

    _reserva(app, "2099-10-04", precio=100000)            # domingo
    _reserva(app, "2099-10-11", precio=100000)            # domingo
    _reserva(app, "2099-10-11", hora="19:00", precio=100000)
    _reserva(app, "2099-10-06", precio=50000)             # martes
    _reserva(app, "2099-03-01", precio=20000)
    with app.app_context():
        mes = obtener_reporte(1, "2099-10-01", "2099-10-31", "dia")
        anio = obtener_reporte(1, "2099-01-01", "2099-12-31", "mes")
    g = grafico_ventas(mes["serie"], "dia")
    assert len(g["barras"]) == 31
    assert g["mejor"]["detalle"] == "dom 11 oct" and g["mejor"]["total"] == 200000
    assert g["dia_semana"]["nombre"] == "domingos"
    assert max(b["alto"] for b in g["barras"]) == g["base"] - 24

    ga = grafico_ventas(anio["serie"], "mes")
    assert [b["etiqueta"] for b in ga["barras"]][:3] == ["Ene", "Feb", "Mar"]
    assert ga["mejor"]["detalle"] == "Octubre 2099"
    assert grafico_ventas([], "dia") is None

    pagina = _dueno(app).get("/administrador/reportes?modo=mes&periodo=2099-10")
    assert "Ventas por día".encode() in pagina.data
    assert "Ventas del año 2099".encode() in pagina.data
    assert "Mejor día: <strong>dom 11 oct</strong>".encode() in pagina.data
