"""Tienda / cantina interna: productos, ventas, cuentas de cancha, anulaciones, caja y aislamiento."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from CanchaApp.cli import upgrade_database
from CanchaApp.config import hoy_colombia
from CanchaApp.db.caja import obtener_cierre_caja
from CanchaApp.db.canchas import registrar_pago_reserva
from CanchaApp.db.connection import obtener_conexion

CSRF = {"X-CSRF-Token": "t"}


def _sql(app, consulta, params=()):
    with app.app_context():
        c = obtener_conexion()
        cursor = c.execute(consulta, params)
        filas = cursor.fetchall() if consulta.lstrip().upper().startswith("SELECT") else cursor.lastrowid
        c.commit()
        c.close()
        return filas


def _uno(app, consulta, params=()):
    return _sql(app, consulta, params)[0]


def _cliente(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def _dueno(app, usuario_id=1):
    return _cliente(app, usuario_id=usuario_id, tipo_usuario="administrador")


def _preparar(app):
    """Dueño 1: negocio 1 (sede A) y negocio 2 (sede B). Empleado A (4) y B (5). Otro dueño (3): negocio 3."""
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion) VALUES (1,'Sede B','Calle 2')")
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion) VALUES (3,'Ajeno','Calle 3')")
    _sql(app, "INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
              "VALUES ('Cancha B','Calle 2',100000,'Fútbol 5','imagenes/cancha1.jpg',1,2)")
    for nombre, negocio in (("Empleado A", 1), ("Empleado B", 2)):
        _sql(app, "INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario,negocio_id,activo) "
                  "VALUES (?,?,'x','empleado',?,1)", (nombre, nombre.replace(" ", "") + "@test.invalid", negocio))


def _empleado(app, sede="A"):
    if sede == "A":
        return _cliente(app, usuario_id=4, tipo_usuario="empleado", dueno_id=1, negocio_id=1)
    return _cliente(app, usuario_id=5, tipo_usuario="empleado", dueno_id=1, negocio_id=2)


def _crear_producto(client, **datos):
    base = {"nombre": "Cerveza", "categoria": "Cerveza", "precio_venta": 5000, "costo_compra": 3000}
    base.update(datos)
    r = client.post("/administrador/tienda/producto/crear", json=base, headers=CSRF)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["producto"]


def _vender(client, cuerpo, status=200):
    r = client.post("/administrador/tienda/venta/guardar", json=cuerpo, headers=CSRF)
    assert r.status_code == status, r.get_json()
    return r.get_json()


def _reserva_hoy(app, cancha_id=1, hora="23:00"):
    return _sql(app, "INSERT INTO reservas (usuario_id,cancha_id,fecha,hora,estado,nombre_reserva,precio_aplicado) "
                     "VALUES (2,?,?,?,'confirmada','Los Pibes',100000)",
                (cancha_id, hoy_colombia().isoformat(), hora))


def _stock(app, producto_id):
    return _uno(app, "SELECT stock_actual FROM tienda_productos WHERE id = ?", (producto_id,))["stock_actual"]


# 1 ---------------------------------------------------------------------------
def test_migracion_idempotente_y_codigo_unico_por_negocio(app):
    _preparar(app)
    engine = app.extensions["database"]
    for _ in range(2):
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = '0009'"))
        upgrade_database(engine)
    assert _uno(app, "SELECT version_num FROM alembic_version")["version_num"] == "0011"
    insertar = ("INSERT INTO tienda_productos (administrador_id,negocio_id,codigo,nombre,precio_venta,creado_en) "
                "VALUES (1,?,?,?,1000,'2099-01-01')")
    _sql(app, insertar, (1, "", "Sin código 1"))
    _sql(app, insertar, (1, "", "Sin código 2"))  # varios vacíos en el mismo negocio
    _sql(app, insertar, (1, "244", "Empanada A"))
    _sql(app, insertar, (2, "244", "Empanada B"))  # mismo código en otro negocio
    with pytest.raises(IntegrityError):
        _sql(app, insertar, (1, "244", "Repetida"))


# 2 ---------------------------------------------------------------------------
def test_empleado_crea_edita_precio_y_registra_compra(app):
    _preparar(app)
    emp = _empleado(app)
    p = _crear_producto(emp, codigo=" 244 ", nombre="Empanada", categoria="Snack", precio_venta=3000,
                        costo_compra=1500, negocio_id=2)  # negocio_id ajeno se ignora: queda en su sede
    assert p["codigo"] == "244" and p["negocio_id"] == 1
    # Código repetido en el mismo negocio: rechazado
    r = emp.post("/administrador/tienda/producto/crear", headers=CSRF,
                 json={"codigo": "244", "nombre": "Otra", "categoria": "Snack", "precio_venta": 1})
    assert r.status_code == 400
    r = emp.post(f"/administrador/tienda/producto/{p['id']}/editar", headers=CSRF, json={
        "codigo": "244", "nombre": "Empanada", "categoria": "Snack", "precio_venta": 3500,
        "costo_compra": 1500, "motivo_precio": "Subió la harina"})
    assert r.status_code == 200
    hist = _sql(app, "SELECT * FROM tienda_precio_historial WHERE producto_id = ?", (p["id"],))
    assert len(hist) == 1
    h = hist[0]
    assert (h["campo"], h["valor_anterior"], h["valor_nuevo"], h["usuario_id"], h["motivo"]) == (
        "precio_venta", 3000, 3500, 4, "Subió la harina")
    r = emp.post("/administrador/tienda/inventario/movimiento", headers=CSRF,
                 json={"producto_id": p["id"], "tipo": "entrada", "cantidad": 24, "costo_unitario": 1600})
    assert r.status_code == 200
    assert _stock(app, p["id"]) == 24
    costo = _sql(app, "SELECT * FROM tienda_precio_historial WHERE producto_id = ? AND campo = 'costo_compra'",
                 (p["id"],))
    assert len(costo) == 1 and (costo[0]["valor_anterior"], costo[0]["valor_nuevo"]) == (1500, 1600)
    # Merma resta; categoría inválida o precio 0 rechazados
    emp.post("/administrador/tienda/inventario/movimiento", headers=CSRF,
             json={"producto_id": p["id"], "tipo": "merma", "cantidad": 2})
    assert _stock(app, p["id"]) == 22
    for malo in ({"categoria": "Combo"}, {"precio_venta": 0}):
        datos = {"nombre": "X", "categoria": "Snack", "precio_venta": 100, **malo}
        assert emp.post("/administrador/tienda/producto/crear", json=datos, headers=CSRF).status_code == 400


# 3 ---------------------------------------------------------------------------
def test_venta_rapida_de_6_cervezas_con_pago_mixto(app):
    _preparar(app)
    dueno = _dueno(app)
    cerveza = _crear_producto(dueno, negocio_id=1, stock_actual=24)
    pagos_reserva_antes = _uno(app, "SELECT COUNT(*) AS n FROM reserva_pagos")["n"]
    r = _vender(dueno, {
        "negocio_id": 1, "total": 1,  # el total enviado por JS se ignora
        "items": [{"producto_id": cerveza["id"], "cantidad": 6}],
        "pagos": [{"metodo_pago": "Efectivo", "monto": 20000}, {"metodo_pago": "Transferencia", "monto": 10000}],
    })
    venta = r["venta"]
    assert venta["total"] == 30000 and venta["estado"] == "pagada" and venta["monto_pagado"] == 30000
    assert r["stocks"][str(cerveza["id"])] == 18
    assert _stock(app, cerveza["id"]) == 18
    pagos = _sql(app, "SELECT metodo_pago, monto FROM tienda_pagos WHERE venta_id = ? ORDER BY id", (venta["id"],))
    assert [(p["metodo_pago"], p["monto"]) for p in pagos] == [("Efectivo", 20000), ("Transferencia", 10000)]
    mov = _uno(app, "SELECT * FROM tienda_inventario_mov WHERE venta_id = ? AND tipo = 'venta'", (venta["id"],))
    assert mov["cantidad"] == -6
    item = _uno(app, "SELECT * FROM tienda_venta_items WHERE venta_id = ?", (venta["id"],))
    assert (item["nombre_snapshot"], item["precio_unitario"], item["costo_unitario"]) == ("Cerveza", 5000, 3000)
    assert _uno(app, "SELECT COUNT(*) AS n FROM reserva_pagos")["n"] == pagos_reserva_antes
    # Pagos que superan el total: rechazado y sin efectos
    _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 1}],
                    "pagos": [{"metodo_pago": "Efectivo", "monto": 9000}]}, status=400)
    # Método fuera de METODOS_PAGO: rechazado
    _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 1}],
                    "pagos": [{"metodo_pago": "Nequi", "monto": 5000}]}, status=400)
    assert _stock(app, cerveza["id"]) == 18


# 4 ---------------------------------------------------------------------------
def test_cuenta_abierta_de_reserva_se_suma_y_se_cobra_despues(app):
    _preparar(app)
    emp = _empleado(app)
    cerveza = _crear_producto(emp, stock_actual=10)
    papas = _crear_producto(emp, nombre="Papas", categoria="Snack", precio_venta=2500, costo_compra=1000)
    reserva_id = _reserva_hoy(app)
    r1 = _vender(emp, {"reserva_id": reserva_id, "items": [{"producto_id": cerveza["id"], "cantidad": 2}]})
    assert r1["venta"]["estado"] == "abierta" and r1["venta"]["reserva_id"] == reserva_id
    assert "Cancha de prueba" in r1["venta"]["etiqueta"]
    r2 = _vender(emp, {"reserva_id": reserva_id, "items": [{"producto_id": papas["id"], "cantidad": 2}]})
    assert r2["venta"]["id"] == r1["venta"]["id"] and r2["venta"]["total"] == 15000
    venta_id = r1["venta"]["id"]
    html = emp.get("/administrador/tienda?tab=cuentas").get_data(as_text=True)
    assert "Saldo $15.000" in html or "15.000" in html
    r = emp.post(f"/administrador/tienda/venta/{venta_id}/cobrar", headers=CSRF,
                 json={"pagos": [{"metodo_pago": "Efectivo", "monto": 5000}]})
    assert r.get_json()["venta"]["estado"] == "abierta" and r.get_json()["venta"]["saldo"] == 10000
    r = emp.post(f"/administrador/tienda/venta/{venta_id}/cobrar", headers=CSRF,
                 json={"pagos": [{"metodo_pago": "Tarjeta", "monto": 10000}]})
    assert r.get_json()["venta"]["estado"] == "pagada"
    # Cerrada: no se puede volver a cobrar ni sumar
    r = emp.post(f"/administrador/tienda/venta/{venta_id}/cobrar", headers=CSRF,
                 json={"pagos": [{"metodo_pago": "Efectivo", "monto": 1}]})
    assert r.status_code == 400
    # La página con ?reserva_id prellena la cuenta de esa reserva
    html = emp.get(f"/administrador/tienda?reserva_id={reserva_id}").get_data(as_text=True)
    assert f'value="r:{reserva_id}" selected' in html


# 5 ---------------------------------------------------------------------------
def test_vender_sin_stock_deja_stock_negativo(app):
    _preparar(app)
    dueno = _dueno(app)
    agua = _crear_producto(dueno, negocio_id=1, nombre="Agua", categoria="Bebida", precio_venta=2000)
    r = _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": agua["id"], "cantidad": 2}],
                        "pagos": [{"metodo_pago": "Efectivo", "monto": 4000}]})
    assert r["venta"]["estado"] == "pagada"
    assert _stock(app, agua["id"]) == -2


# 6 ---------------------------------------------------------------------------
def test_anulacion_con_motivo_devuelve_dinero_y_stock_sin_borrar(app):
    _preparar(app)
    emp = _empleado(app)
    cerveza = _crear_producto(emp, stock_actual=12)
    venta = _vender(emp, {"items": [{"producto_id": cerveza["id"], "cantidad": 6}], "pagos": [
        {"metodo_pago": "Efectivo", "monto": 20000}, {"metodo_pago": "Transferencia", "monto": 10000}]})["venta"]
    url = f"/administrador/tienda/venta/{venta['id']}/anular"
    assert emp.post(url, json={"motivo_anulacion": "no"}, headers=CSRF).status_code == 400
    r = emp.post(url, json={"motivo_anulacion": "Se cobró dos veces"}, headers=CSRF)
    assert r.status_code == 200
    v = _uno(app, "SELECT * FROM tienda_ventas WHERE id = ?", (venta["id"],))
    assert v["estado"] == "anulada" and v["anulada_por"] == 4 and v["anulada_en"]
    assert v["motivo_anulacion"] == "Se cobró dos veces"
    devs = _sql(app, "SELECT metodo_pago, monto FROM tienda_pagos WHERE venta_id = ? AND tipo_movimiento = 'devolucion' "
                     "ORDER BY metodo_pago", (venta["id"],))
    assert [(d["metodo_pago"], d["monto"]) for d in devs] == [("Efectivo", -20000), ("Transferencia", -10000)]
    assert _uno(app, "SELECT COALESCE(SUM(monto),0) AS s FROM tienda_pagos WHERE venta_id = ?", (venta["id"],))["s"] == 0
    assert _stock(app, cerveza["id"]) == 12
    mov = _uno(app, "SELECT * FROM tienda_inventario_mov WHERE venta_id = ? AND tipo = 'anulacion'", (venta["id"],))
    assert mov["cantidad"] == 6
    # Nada se borró: ítems y pagos originales siguen ahí
    assert _uno(app, "SELECT COUNT(*) AS n FROM tienda_venta_items WHERE venta_id = ?", (venta["id"],))["n"] == 1
    assert _uno(app, "SELECT COUNT(*) AS n FROM tienda_pagos WHERE venta_id = ?", (venta["id"],))["n"] == 4
    assert emp.post(url, json={"motivo_anulacion": "Otra vez"}, headers=CSRF).status_code == 400
    assert _stock(app, cerveza["id"]) == 12


# 7 ---------------------------------------------------------------------------
def test_cierre_de_caja_separa_canchas_y_tienda_con_alertas(app):
    _preparar(app)
    dueno = _dueno(app)
    cerveza = _crear_producto(dueno, negocio_id=1, stock_actual=50)
    reserva_id = _reserva_hoy(app)
    with app.app_context():
        assert registrar_pago_reserva(reserva_id, 1, 40000, "Efectivo")[0]
    _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 4}],
                    "pagos": [{"metodo_pago": "Efectivo", "monto": 20000}]})
    anulada = _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 1}],
                              "pagos": [{"metodo_pago": "Transferencia", "monto": 5000}]})["venta"]
    dueno.post(f"/administrador/tienda/venta/{anulada['id']}/anular", json={"motivo_anulacion": "Error"}, headers=CSRF)
    _vender(dueno, {"reserva_id": reserva_id, "items": [{"producto_id": cerveza["id"], "cantidad": 2}]})
    dueno.post(f"/administrador/tienda/producto/{cerveza['id']}/editar", headers=CSRF, json={
        "nombre": "Cerveza", "categoria": "Cerveza", "precio_venta": 5500, "costo_compra": 3000})
    hoy = hoy_colombia().isoformat()
    with app.app_context():
        caja = obtener_cierre_caja(1, hoy)
    assert caja["ingresos_canchas"] == 40000
    assert caja["ingresos_tienda"] == 25000
    assert caja["devoluciones_tienda"] == 5000
    assert caja["total_recibido"] == 65000
    assert caja["devoluciones"] == 5000
    assert caja["neto_caja"] == 60000
    metodos = {m["metodo"]: m["total"] for m in caja["por_metodo"]}
    assert metodos["Efectivo"] == 60000 and metodos["Transferencia"] == 5000
    assert len(caja["cuentas_tienda_abiertas"]) == 1 and caja["cuentas_tienda_abiertas"][0]["saldo"] == 10000
    assert len(caja["ventas_anuladas_hoy"]) == 1 and caja["ventas_anuladas_hoy"][0]["motivo"] == "Error"
    assert len(caja["cambios_precio_hoy"]) == 1 and caja["cambios_precio_hoy"][0]["nuevo"] == 5500
    # Los movimientos de canchas no incluyen la tienda
    assert len(caja["movimientos"]) == 1
    html = dueno.get("/administrador/caja").get_data(as_text=True)
    assert "Alertas de la tienda" in html and "Movimientos de la tienda" in html
    # Empleado: solo lo que él registró en su sede
    emp = _empleado(app)
    _vender(emp, {"items": [{"producto_id": cerveza["id"], "cantidad": 1}],
                  "pagos": [{"metodo_pago": "Efectivo", "monto": 5500}]})
    with app.app_context():
        caja_emp = obtener_cierre_caja(1, hoy, negocio_id=1, registrado_por=4)
    assert caja_emp["ingresos_tienda"] == 5500 and caja_emp["ingresos_canchas"] == 0
    assert caja_emp["cuentas_tienda_abiertas"] == [] and caja_emp["ventas_anuladas_hoy"] == []


# 8 ---------------------------------------------------------------------------
def test_aislamiento_entre_sedes_y_entre_duenos(app):
    _preparar(app)
    emp_b = _empleado(app, "B")
    prod_b = _crear_producto(emp_b, nombre="Cerveza B")
    venta_b = _vender(emp_b, {"items": [{"producto_id": prod_b["id"], "cantidad": 1}]})["venta"]
    assert prod_b["negocio_id"] == 2 and venta_b["estado"] == "abierta"

    emp_a = _empleado(app, "A")
    html = emp_a.get("/administrador/tienda?tab=productos&negocio_id=2").get_data(as_text=True)
    assert "Cerveza B" not in html
    assert "Cerveza B" not in emp_a.get("/administrador/tienda?tab=cuentas").get_data(as_text=True)
    editar = {"nombre": "Hack", "categoria": "Otro", "precio_venta": 1}
    assert emp_a.post(f"/administrador/tienda/producto/{prod_b['id']}/editar", json=editar, headers=CSRF).status_code == 400
    assert emp_a.post(f"/administrador/tienda/producto/{prod_b['id']}/toggle", json={}, headers=CSRF).status_code == 400
    assert emp_a.post("/administrador/tienda/inventario/movimiento", headers=CSRF,
                      json={"producto_id": prod_b["id"], "tipo": "entrada", "cantidad": 5}).status_code == 400
    _vender(emp_a, {"items": [{"producto_id": prod_b["id"], "cantidad": 1}]}, status=400)
    _vender(emp_a, {"venta_id": venta_b["id"], "items": [], "pagos": [{"metodo_pago": "Efectivo", "monto": 1}]},
            status=400)
    assert emp_a.post(f"/administrador/tienda/venta/{venta_b['id']}/cobrar", headers=CSRF,
                      json={"pagos": [{"metodo_pago": "Efectivo", "monto": 5000}]}).status_code == 400
    assert emp_a.post(f"/administrador/tienda/venta/{venta_b['id']}/anular", headers=CSRF,
                      json={"motivo_anulacion": "Intento ajeno"}).status_code == 400
    reserva_b = _reserva_hoy(app, cancha_id=2)
    _vender(emp_a, {"reserva_id": reserva_b, "items": []}, status=400)

    otro = _dueno(app, usuario_id=3)
    assert otro.post(f"/administrador/tienda/producto/{prod_b['id']}/editar", json=editar, headers=CSRF).status_code == 400
    assert otro.post(f"/administrador/tienda/venta/{venta_b['id']}/anular", headers=CSRF,
                     json={"motivo_anulacion": "Intento ajeno"}).status_code == 400
    assert otro.post("/administrador/tienda/producto/crear", headers=CSRF,
                     json={"negocio_id": 1, **editar}).status_code == 400
    assert "Cerveza B" not in otro.get("/administrador/tienda?tab=productos").get_data(as_text=True)

    v = _uno(app, "SELECT * FROM tienda_ventas WHERE id = ?", (venta_b["id"],))
    p = _uno(app, "SELECT * FROM tienda_productos WHERE id = ?", (prod_b["id"],))
    assert v["estado"] == "abierta" and p["nombre"] == "Cerveza B" and p["activo"] == 1 and p["stock_actual"] == -1

    assert emp_a.get("/administrador/tienda/auditoria").status_code == 302
    assert _dueno(app).get("/administrador/tienda/auditoria").status_code == 200
    # El dueño sí ve la sede B
    assert "Cerveza B" in _dueno(app).get("/administrador/tienda?tab=productos&negocio_id=2").get_data(as_text=True)


# 9 ---------------------------------------------------------------------------
@pytest.mark.parametrize("ruta", [
    "/administrador/tienda/venta/guardar",
    "/administrador/tienda/venta/1/cobrar",
    "/administrador/tienda/venta/1/anular",
    "/administrador/tienda/producto/crear",
    "/administrador/tienda/producto/1/editar",
    "/administrador/tienda/producto/1/toggle",
    "/administrador/tienda/inventario/movimiento",
])
def test_csrf_obligatorio_en_post(app, ruta):
    client = _dueno(app)
    assert client.post(ruta, json={}).status_code == 403
    assert client.post(ruta, json={}, headers={"X-CSRF-Token": "otro"}).status_code == 403


def test_pagina_tienda_renderiza_y_escapa_nombres(app):
    _preparar(app)
    dueno = _dueno(app)
    _crear_producto(dueno, negocio_id=1, nombre="<script>alert(1)</script>", codigo="x1")
    html = dueno.get("/administrador/tienda").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "Código de barras, código corto (ej. 244) o nombre" in html
    agenda = dueno.get("/administrador").get_data(as_text=True)
    assert 'href="/administrador/tienda"' in agenda


def test_navegacion_tienda_abajo_y_clientes_arriba(app):
    _preparar(app)
    agenda = _dueno(app).get("/administrador").get_data(as_text=True)
    abajo = agenda[agenda.index('class="app-bottom-nav"'):]
    arriba = agenda[agenda.index('class="app-topbar'):agenda.index("</header>")]
    assert 'href="/administrador/tienda"' in abajo and 'href="/administrador/clientes"' not in abajo
    assert 'href="/administrador/clientes"' in arriba and 'href="/administrador/caja"' not in arriba
    # El dueño llega al cierre del día desde Reportes
    assert "/administrador/caja" in _dueno(app).get("/administrador/reportes").get_data(as_text=True)
    # El empleado ve Tienda y Caja abajo, y Clientes arriba
    html = _empleado(app).get("/administrador").get_data(as_text=True)
    abajo = html[html.index('class="app-bottom-nav"'):]
    assert 'href="/administrador/tienda"' in abajo and 'href="/administrador/caja"' in abajo
    assert 'href="/administrador/clientes"' in html[html.index('class="app-topbar'):html.index("</header>")]


def test_precio_por_mayoreo(app):
    _preparar(app)
    dueno = _dueno(app)
    # Mayoreo debe ser más barato y con cantidad mínima >= 2
    for malo in ({"precio_mayoreo": 5000, "cantidad_mayoreo": 6}, {"precio_mayoreo": 4500, "cantidad_mayoreo": 1}):
        datos = {"nombre": "X", "categoria": "Cerveza", "precio_venta": 5000, "negocio_id": 1, **malo}
        assert dueno.post("/administrador/tienda/producto/crear", json=datos, headers=CSRF).status_code == 400
    cerveza = _crear_producto(dueno, negocio_id=1, precio_mayoreo=4500, cantidad_mayoreo=6)
    assert (cerveza["precio_mayoreo"], cerveza["cantidad_mayoreo"]) == (4500, 6)
    # Menos de 6: precio normal. 6 o más: todas a precio por mayoreo.
    venta = _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 5}]})["venta"]
    assert venta["total"] == 25000
    venta = _vender(dueno, {"negocio_id": 1, "items": [{"producto_id": cerveza["id"], "cantidad": 6}],
                            "pagos": [{"metodo_pago": "Efectivo", "monto": 27000}]})["venta"]
    assert venta["total"] == 27000 and venta["estado"] == "pagada"
    # Cuenta abierta: 3 + 3 alcanza el mayoreo y rebaja también las primeras 3
    reserva_id = _reserva_hoy(app)
    _vender(dueno, {"reserva_id": reserva_id, "items": [{"producto_id": cerveza["id"], "cantidad": 3}]})
    venta = _vender(dueno, {"reserva_id": reserva_id, "items": [{"producto_id": cerveza["id"], "cantidad": 3}]})["venta"]
    assert venta["total"] == 27000
    # Cambiar el precio por mayoreo queda en el historial
    r = dueno.post(f"/administrador/tienda/producto/{cerveza['id']}/editar", headers=CSRF, json={
        "nombre": "Cerveza", "categoria": "Cerveza", "precio_venta": 5000, "costo_compra": 3000,
        "precio_mayoreo": 4000, "cantidad_mayoreo": 12})
    assert r.status_code == 200
    h = _uno(app, "SELECT * FROM tienda_precio_historial WHERE campo = 'precio_mayoreo'")
    assert (h["valor_anterior"], h["valor_nuevo"]) == (4500, 4000)
    assert "Precio por mayoreo" in dueno.get("/administrador/tienda/auditoria").get_data(as_text=True)
