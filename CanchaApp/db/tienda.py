"""Tienda / cantina interna del negocio: productos, ventas, inventario y auditoría.

El dinero de la tienda vive en ``tienda_pagos`` y nunca en ``reserva_pagos``: los
reportes de alquiler de canchas no cambian. Todo se filtra por ``administrador_id``
y, cuando se indica (empleado o negocio elegido), por ``negocio_id``. Nada se borra
físicamente: los productos se desactivan y las ventas se anulan con motivo.
"""

from CanchaApp.config import METODOS_PAGO, ahora_colombia, metodo_pago_normalizado
from CanchaApp.db.connection import obtener_conexion

CATEGORIAS = ("Cerveza", "Bebida", "Snack", "Otro")
TIPOS_MOVIMIENTO_MANUAL = ("entrada", "merma", "ajuste")
MAX_PRECIO = 100_000_000
MAX_CANTIDAD = 9_999
MAX_CODIGO = 64


class TiendaError(ValueError):
    """Error de validación o de permisos con un mensaje listo para mostrar."""


# ----------------------------------------------------------------- utilidades

def normalizar_codigo(codigo):
    return (codigo or "").strip().upper()[:MAX_CODIGO]


def _entero(valor, nombre, minimo=None, maximo=MAX_PRECIO):
    if isinstance(valor, bool):
        raise TiendaError(f"{nombre} no es válido.")
    if isinstance(valor, int):
        numero = valor
    else:
        texto = str(valor if valor is not None else "").replace("$", "").replace(".", "").replace(",", "").strip()
        if texto.startswith("-"):
            signo, texto = -1, texto[1:]
        else:
            signo = 1
        if not texto.isdigit():
            raise TiendaError(f"{nombre} no es válido.")
        numero = signo * int(texto)
    if minimo is not None and numero < minimo:
        raise TiendaError(f"{nombre} debe ser mayor o igual a {minimo}.")
    if abs(numero) > maximo:
        raise TiendaError(f"{nombre} es demasiado grande.")
    return numero


def _ahora():
    return ahora_colombia().isoformat(timespec="seconds")


def _filtro_negocio(columna, negocio_id, params):
    if negocio_id:
        params.append(int(negocio_id))
        return f" AND {columna} = ?"
    return ""


def _negocio_del_dueno(conexion, administrador_id, negocio_id):
    if not negocio_id:
        raise TiendaError("Elige el negocio de la tienda.")
    fila = conexion.execute(
        "SELECT id FROM negocios WHERE id = ? AND administrador_id = ?", (int(negocio_id), administrador_id)
    ).fetchone()
    if not fila:
        raise TiendaError("Ese negocio no es tuyo.")
    return int(fila["id"])


def _producto_dict(fila):
    return {
        "id": fila["id"],
        "negocio_id": fila["negocio_id"],
        "codigo": fila["codigo"] or "",
        "nombre": fila["nombre"],
        "categoria": fila["categoria"],
        "precio_venta": int(fila["precio_venta"] or 0),
        "costo_compra": int(fila["costo_compra"] or 0),
        "stock_actual": int(fila["stock_actual"] or 0),
        "stock_minimo": int(fila["stock_minimo"] or 0),
        "precio_mayoreo": int(fila["precio_mayoreo"] or 0),
        "cantidad_mayoreo": int(fila["cantidad_mayoreo"] or 0),
        "activo": int(fila["activo"] or 0),
    }


# ----------------------------------------------------------------- productos

def listar_productos(administrador_id, negocio_id=None, solo_activos=False):
    """Productos del dueño (o de un negocio) en una sola consulta."""
    params = [administrador_id]
    filtro = _filtro_negocio("negocio_id", negocio_id, params)
    if solo_activos:
        filtro += " AND activo = 1"
    conexion = obtener_conexion()
    try:
        filas = conexion.execute(
            f"""
            SELECT id, negocio_id, codigo, nombre, categoria, precio_venta, costo_compra,
                   stock_actual, stock_minimo, precio_mayoreo, cantidad_mayoreo, activo
            FROM tienda_productos
            WHERE administrador_id = ?{filtro}
            ORDER BY activo DESC, categoria, nombre
            """,
            params,
        ).fetchall()
    finally:
        conexion.close()
    return [_producto_dict(f) for f in filas]


def _producto_propio(conexion, administrador_id, producto_id, negocio_id=None):
    params = [int(producto_id), administrador_id]
    filtro = _filtro_negocio("negocio_id", negocio_id, params)
    fila = conexion.execute(
        f"SELECT * FROM tienda_productos WHERE id = ? AND administrador_id = ?{filtro}", params
    ).fetchone()
    if not fila:
        raise TiendaError("Ese producto no existe en tu tienda.")
    return fila


def obtener_producto(administrador_id, producto_id, negocio_id=None):
    conexion = obtener_conexion()
    try:
        return _producto_dict(_producto_propio(conexion, administrador_id, producto_id, negocio_id))
    finally:
        conexion.close()


def _validar_datos_producto(datos):
    nombre = (datos.get("nombre") or "").strip()[:120]
    if not nombre:
        raise TiendaError("Escribe el nombre del producto.")
    categoria = (datos.get("categoria") or "Bebida").strip()
    if categoria not in CATEGORIAS:
        raise TiendaError("Elige una categoría válida (Cerveza, Bebida, Snack u Otro).")
    precio = _entero(datos.get("precio_venta"), "El precio de venta", minimo=1)
    costo = _entero(datos.get("costo_compra") or 0, "El costo de compra", minimo=0)
    minimo = _entero(datos.get("stock_minimo") or 0, "El stock mínimo", minimo=0, maximo=MAX_CANTIDAD)
    precio_mayoreo = _entero(datos.get("precio_mayoreo") or 0, "El precio por mayoreo", minimo=0)
    cantidad_mayoreo = _entero(datos.get("cantidad_mayoreo") or 0, "La cantidad para mayoreo", minimo=0,
                               maximo=MAX_CANTIDAD)
    if precio_mayoreo:
        if precio_mayoreo >= precio:
            raise TiendaError("El precio por mayoreo debe ser más barato que el precio normal.")
        if cantidad_mayoreo < 2:
            raise TiendaError("Indica desde cuántas unidades aplica el precio por mayoreo (mínimo 2).")
    else:
        cantidad_mayoreo = 0
    return {
        "codigo": normalizar_codigo(datos.get("codigo")),
        "nombre": nombre,
        "categoria": categoria,
        "precio_venta": precio,
        "costo_compra": costo,
        "stock_minimo": minimo,
        "precio_mayoreo": precio_mayoreo,
        "cantidad_mayoreo": cantidad_mayoreo,
    }


def _codigo_libre(conexion, negocio_id, codigo, excluir_id=None):
    if not codigo:
        return
    fila = conexion.execute(
        "SELECT id, nombre FROM tienda_productos WHERE negocio_id = ? AND codigo = ? AND id <> ?",
        (negocio_id, codigo, int(excluir_id or 0)),
    ).fetchone()
    if fila:
        raise TiendaError(f"El código {codigo} ya es de «{fila['nombre']}» en este negocio.")


def _registrar_cambio_precio(conexion, producto, campo, anterior, nuevo, usuario_id, motivo):
    if int(anterior or 0) == int(nuevo):
        return
    conexion.execute(
        """
        INSERT INTO tienda_precio_historial
            (administrador_id, negocio_id, producto_id, campo, valor_anterior, valor_nuevo, motivo, usuario_id, creado_en)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (producto["administrador_id"], producto["negocio_id"], producto["id"], campo, int(anterior or 0),
         int(nuevo), (motivo or "").strip()[:180], usuario_id, _ahora()),
    )


def crear_producto(administrador_id, negocio_id, datos, usuario_id):
    """Crea un producto en un negocio del dueño. Devuelve el producto creado."""
    valores = _validar_datos_producto(datos)
    stock_inicial = _entero(datos.get("stock_actual") or 0, "El stock inicial", minimo=0, maximo=MAX_CANTIDAD)
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        negocio_id = _negocio_del_dueno(conexion, administrador_id, negocio_id)
        _codigo_libre(conexion, negocio_id, valores["codigo"])
        ahora = _ahora()
        cursor = conexion.execute(
            """
            INSERT INTO tienda_productos
                (administrador_id, negocio_id, codigo, nombre, categoria, precio_venta, costo_compra,
                 stock_actual, stock_minimo, precio_mayoreo, cantidad_mayoreo, activo, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (administrador_id, negocio_id, valores["codigo"], valores["nombre"], valores["categoria"],
             valores["precio_venta"], valores["costo_compra"], stock_inicial, valores["stock_minimo"],
             valores["precio_mayoreo"], valores["cantidad_mayoreo"], ahora),
        )
        producto_id = cursor.lastrowid
        if stock_inicial:
            conexion.execute(
                """
                INSERT INTO tienda_inventario_mov
                    (administrador_id, negocio_id, producto_id, tipo, cantidad, costo_unitario, nota,
                     registrado_por, creado_en)
                VALUES (?, ?, ?, 'entrada', ?, ?, 'Stock inicial', ?, ?)
                """,
                (administrador_id, negocio_id, producto_id, stock_inicial, valores["costo_compra"], usuario_id, ahora),
            )
        fila = conexion.execute("SELECT * FROM tienda_productos WHERE id = ?", (producto_id,)).fetchone()
        conexion.commit()
        return _producto_dict(fila)
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def editar_producto(administrador_id, producto_id, datos, usuario_id, negocio_id=None):
    """Edita un producto; cada cambio de precio o costo queda en tienda_precio_historial."""
    valores = _validar_datos_producto(datos)
    motivo = datos.get("motivo_precio") or ""
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        producto = _producto_propio(conexion, administrador_id, producto_id, negocio_id)
        _codigo_libre(conexion, producto["negocio_id"], valores["codigo"], excluir_id=producto["id"])
        _registrar_cambio_precio(conexion, producto, "precio_venta", producto["precio_venta"],
                                 valores["precio_venta"], usuario_id, motivo)
        _registrar_cambio_precio(conexion, producto, "costo_compra", producto["costo_compra"],
                                 valores["costo_compra"], usuario_id, motivo)
        _registrar_cambio_precio(conexion, producto, "precio_mayoreo", producto["precio_mayoreo"],
                                 valores["precio_mayoreo"], usuario_id, motivo)
        conexion.execute(
            """
            UPDATE tienda_productos
            SET codigo = ?, nombre = ?, categoria = ?, precio_venta = ?, costo_compra = ?, stock_minimo = ?,
                precio_mayoreo = ?, cantidad_mayoreo = ?
            WHERE id = ?
            """,
            (valores["codigo"], valores["nombre"], valores["categoria"], valores["precio_venta"],
             valores["costo_compra"], valores["stock_minimo"], valores["precio_mayoreo"],
             valores["cantidad_mayoreo"], producto["id"]),
        )
        fila = conexion.execute("SELECT * FROM tienda_productos WHERE id = ?", (producto["id"],)).fetchone()
        conexion.commit()
        return _producto_dict(fila)
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def cambiar_estado_producto(administrador_id, producto_id, negocio_id=None):
    """Activa o desactiva un producto (nunca se borra). Devuelve el producto actualizado."""
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        producto = _producto_propio(conexion, administrador_id, producto_id, negocio_id)
        conexion.execute(
            "UPDATE tienda_productos SET activo = ? WHERE id = ?",
            (0 if int(producto["activo"] or 0) else 1, producto["id"]),
        )
        fila = conexion.execute("SELECT * FROM tienda_productos WHERE id = ?", (producto["id"],)).fetchone()
        conexion.commit()
        return _producto_dict(fila)
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def registrar_movimiento_inventario(administrador_id, producto_id, tipo, cantidad, usuario_id,
                                    negocio_id=None, costo_unitario=None, nota=""):
    """Compra (entrada), merma o ajuste de stock.

    - entrada: cantidad > 0 suma stock; si trae costo_unitario distinto, actualiza costo_compra
      y deja traza en tienda_precio_historial.
    - merma: cantidad > 0 que se resta del stock.
    - ajuste: cantidad con signo (+/-) para cuadrar el conteo físico.
    """
    if tipo not in TIPOS_MOVIMIENTO_MANUAL:
        raise TiendaError("Tipo de movimiento no válido.")
    cantidad = _entero(cantidad, "La cantidad", maximo=MAX_CANTIDAD)
    if tipo in ("entrada", "merma") and cantidad <= 0:
        raise TiendaError("La cantidad debe ser mayor que cero.")
    if tipo == "ajuste" and cantidad == 0:
        raise TiendaError("El ajuste debe sumar o restar al menos una unidad.")
    if tipo == "merma":
        cantidad = -cantidad
    costo = None
    if tipo == "entrada" and costo_unitario not in (None, ""):
        costo = _entero(costo_unitario, "El costo unitario", minimo=0)
    nota = (nota or "").strip()[:180]
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        producto = _producto_propio(conexion, administrador_id, producto_id, negocio_id)
        costo_mov = costo if costo is not None else int(producto["costo_compra"] or 0)
        conexion.execute(
            """
            INSERT INTO tienda_inventario_mov
                (administrador_id, negocio_id, producto_id, tipo, cantidad, costo_unitario, nota,
                 registrado_por, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (administrador_id, producto["negocio_id"], producto["id"], tipo, cantidad, costo_mov, nota,
             usuario_id, _ahora()),
        )
        conexion.execute(
            "UPDATE tienda_productos SET stock_actual = stock_actual + ? WHERE id = ?", (cantidad, producto["id"])
        )
        if costo is not None and costo != int(producto["costo_compra"] or 0):
            _registrar_cambio_precio(conexion, producto, "costo_compra", producto["costo_compra"], costo,
                                     usuario_id, nota or "Compra")
            conexion.execute("UPDATE tienda_productos SET costo_compra = ? WHERE id = ?", (costo, producto["id"]))
        fila = conexion.execute("SELECT * FROM tienda_productos WHERE id = ?", (producto["id"],)).fetchone()
        conexion.commit()
        return _producto_dict(fila)
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


# ----------------------------------------------------------------- ventas

def _leer_items(items):
    """[{producto_id, cantidad}] -> {producto_id: cantidad} (suma repetidos)."""
    resultado = {}
    for item in items or []:
        if not isinstance(item, dict):
            raise TiendaError("El carrito no es válido.")
        producto_id = _entero(item.get("producto_id"), "El producto", minimo=1, maximo=2**31)
        cantidad = _entero(item.get("cantidad"), "La cantidad", minimo=1, maximo=MAX_CANTIDAD)
        resultado[producto_id] = resultado.get(producto_id, 0) + cantidad
        if resultado[producto_id] > MAX_CANTIDAD:
            raise TiendaError("La cantidad es demasiado grande.")
    return resultado


def _leer_pagos(pagos):
    resultado = []
    for pago in pagos or []:
        if not isinstance(pago, dict):
            raise TiendaError("Los pagos no son válidos.")
        monto = _entero(pago.get("monto") or 0, "El monto del pago", minimo=0)
        if monto == 0:
            continue
        metodo = (pago.get("metodo_pago") or "").strip()
        if metodo not in METODOS_PAGO:
            raise TiendaError(f"Elige un método de pago válido ({', '.join(METODOS_PAGO)}).")
        resultado.append((metodo, monto))
    return resultado


def _venta_propia(conexion, administrador_id, venta_id, negocio_id=None):
    params = [int(venta_id), administrador_id]
    filtro = _filtro_negocio("negocio_id", negocio_id, params)
    venta = conexion.execute(
        f"SELECT * FROM tienda_ventas WHERE id = ? AND administrador_id = ?{filtro}", params
    ).fetchone()
    if not venta:
        raise TiendaError("Esa venta no existe en tu tienda.")
    return venta


def _reserva_propia(conexion, administrador_id, reserva_id, negocio_id=None):
    params = [int(reserva_id), administrador_id]
    filtro = _filtro_negocio("canchas.negocio_id", negocio_id, params)
    reserva = conexion.execute(
        f"""
        SELECT reservas.id, reservas.fecha, reservas.hora, reservas.estado, reservas.cliente_id,
               COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
               canchas.nombre AS cancha, canchas.negocio_id
        FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
        WHERE reservas.id = ? AND canchas.administrador_id = ?{filtro}
        """,
        params,
    ).fetchone()
    if not reserva:
        raise TiendaError("Esa reserva no es de tu negocio.")
    return reserva


def _etiqueta_reserva(reserva):
    return f"{reserva['cancha']} · {(reserva['hora'] or '')[:5]} · {reserva['cliente']}"[:120]


def _detalle_venta(conexion, venta_id):
    venta = conexion.execute(
        """
        SELECT tienda_ventas.*, negocios.nombre AS negocio, u.nombre AS registrado_por_nombre,
               ua.nombre AS anulada_por_nombre
        FROM tienda_ventas
        JOIN negocios ON negocios.id = tienda_ventas.negocio_id
        LEFT JOIN usuarios u ON u.id = tienda_ventas.registrado_por
        LEFT JOIN usuarios ua ON ua.id = tienda_ventas.anulada_por
        WHERE tienda_ventas.id = ?
        """,
        (venta_id,),
    ).fetchone()
    items = conexion.execute(
        "SELECT * FROM tienda_venta_items WHERE venta_id = ? ORDER BY id", (venta_id,)
    ).fetchall()
    pagos = conexion.execute(
        "SELECT * FROM tienda_pagos WHERE venta_id = ? ORDER BY id", (venta_id,)
    ).fetchall()
    return _venta_dict(venta, items, pagos)


def _venta_dict(venta, items, pagos):
    total = int(venta["total"] or 0)
    pagado = int(venta["monto_pagado"] or 0)
    return {
        "id": venta["id"],
        "negocio_id": venta["negocio_id"],
        "negocio": venta["negocio"] if "negocio" in venta else "",
        "reserva_id": venta["reserva_id"],
        "etiqueta": venta["etiqueta"] or "Mostrador",
        "estado": venta["estado"],
        "total": total,
        "monto_pagado": pagado,
        "saldo": max(0, total - pagado) if venta["estado"] == "abierta" else 0,
        "creado_en": venta["creado_en"] or "",
        "cerrada_en": venta["cerrada_en"] or "",
        "anulada_en": venta["anulada_en"] or "",
        "motivo_anulacion": venta["motivo_anulacion"] or "",
        "registrado_por_nombre": (venta["registrado_por_nombre"] if "registrado_por_nombre" in venta else "") or "",
        "anulada_por_nombre": (venta["anulada_por_nombre"] if "anulada_por_nombre" in venta else "") or "",
        "items": [
            {"producto_id": i["producto_id"], "nombre": i["nombre_snapshot"], "cantidad": int(i["cantidad"]),
             "precio_unitario": int(i["precio_unitario"]), "subtotal": int(i["cantidad"]) * int(i["precio_unitario"])}
            for i in items
        ],
        "pagos": [
            {"metodo": metodo_pago_normalizado(p["metodo_pago"]), "monto": int(p["monto"]),
             "tipo": p["tipo_movimiento"], "fecha_registro": p["fecha_registro"]}
            for p in pagos
        ],
    }


def _aplicar_mayoreo(conexion, venta_id, productos):
    """Precio por mayoreo: si la cuenta ya suma la cantidad mínima de un producto, todas sus
    líneas pasan al precio por mayoreo (solo baja; nunca sube un precio ya congelado)."""
    for producto in productos:
        precio = int(producto["precio_mayoreo"] or 0)
        minimo = int(producto["cantidad_mayoreo"] or 0)
        if not precio or minimo < 2:
            continue
        unidades = int(conexion.execute(
            "SELECT COALESCE(SUM(cantidad), 0) AS n FROM tienda_venta_items WHERE venta_id = ? AND producto_id = ?",
            (venta_id, producto["id"]),
        ).fetchone()["n"] or 0)
        if unidades >= minimo:
            conexion.execute(
                "UPDATE tienda_venta_items SET precio_unitario = ? "
                "WHERE venta_id = ? AND producto_id = ? AND precio_unitario > ?",
                (precio, venta_id, producto["id"], precio),
            )


def guardar_o_cobrar_venta(administrador_id, usuario_id, items=None, negocio_id=None, venta_id=None,
                           reserva_id=None, etiqueta=None, pagos=None):
    """Registra en una sola transacción una venta de mostrador o una cuenta de cancha.

    - Sin ``venta_id`` crea la venta (ligada a ``reserva_id`` si se indica; si esa reserva ya
      tiene una cuenta abierta, suma a esa cuenta).
    - Con ``venta_id`` agrega ítems y/o cobra una cuenta abierta.
    - Congela nombre, precio y costo de cada ítem (precio por mayoreo si la cuenta alcanza la
      cantidad mínima de ese producto), recalcula el total aquí (nunca desde JS),
      descuenta stock aunque quede negativo y registra cada pago (pagos mixtos).
    - Si lo pagado cubre el total, la venta queda ``pagada``.

    Devuelve {"venta": {...}, "stocks": {producto_id: stock}}.
    """
    cantidades = _leer_items(items)
    lista_pagos = _leer_pagos(pagos)
    if not cantidades and not lista_pagos:
        raise TiendaError("Agrega productos al carrito o un pago.")
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        ahora = _ahora()
        venta = None
        if venta_id:
            venta = _venta_propia(conexion, administrador_id, venta_id, negocio_id)
        elif reserva_id:
            reserva = _reserva_propia(conexion, administrador_id, reserva_id, negocio_id)
            venta = conexion.execute(
                """
                SELECT * FROM tienda_ventas
                WHERE reserva_id = ? AND administrador_id = ? AND estado = 'abierta'
                ORDER BY id LIMIT 1
                """,
                (reserva["id"], administrador_id),
            ).fetchone()
            if not venta:
                if reserva["estado"] not in ("confirmada", "pendiente"):
                    raise TiendaError("Esa reserva ya no está activa.")
                cursor = conexion.execute(
                    """
                    INSERT INTO tienda_ventas
                        (administrador_id, negocio_id, reserva_id, cliente_id, etiqueta, estado, total,
                         monto_pagado, registrado_por, creado_en)
                    VALUES (?, ?, ?, ?, ?, 'abierta', 0, 0, ?, ?)
                    """,
                    (administrador_id, reserva["negocio_id"], reserva["id"], reserva["cliente_id"],
                     _etiqueta_reserva(reserva), usuario_id, ahora),
                )
                venta = conexion.execute("SELECT * FROM tienda_ventas WHERE id = ?", (cursor.lastrowid,)).fetchone()
        else:
            if not cantidades:
                raise TiendaError("Agrega productos al carrito.")
            negocio_venta = _negocio_del_dueno(conexion, administrador_id, negocio_id)
            texto = (etiqueta or "").strip()[:120] or "Mostrador"
            cursor = conexion.execute(
                """
                INSERT INTO tienda_ventas
                    (administrador_id, negocio_id, etiqueta, estado, total, monto_pagado, registrado_por, creado_en)
                VALUES (?, ?, ?, 'abierta', 0, 0, ?, ?)
                """,
                (administrador_id, negocio_venta, texto, usuario_id, ahora),
            )
            venta = conexion.execute("SELECT * FROM tienda_ventas WHERE id = ?", (cursor.lastrowid,)).fetchone()

        if venta["estado"] != "abierta":
            raise TiendaError("Esa cuenta ya está cerrada; abre una venta nueva.")
        negocio_venta = venta["negocio_id"]

        stocks = {}
        if cantidades:
            ids = list(cantidades)
            marcas = ",".join("?" for _ in ids)
            productos = {
                p["id"]: p for p in conexion.execute(
                    f"""
                    SELECT * FROM tienda_productos
                    WHERE id IN ({marcas}) AND administrador_id = ? AND negocio_id = ?
                    """,
                    [*ids, administrador_id, negocio_venta],
                ).fetchall()
            }
            for producto_id, cantidad in cantidades.items():
                producto = productos.get(producto_id)
                if not producto:
                    raise TiendaError("Un producto del carrito no es de este negocio.")
                if not int(producto["activo"] or 0):
                    raise TiendaError(f"«{producto['nombre']}» está desactivado.")
                conexion.execute(
                    """
                    INSERT INTO tienda_venta_items
                        (venta_id, producto_id, nombre_snapshot, cantidad, precio_unitario, costo_unitario)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (venta["id"], producto_id, producto["nombre"], cantidad, int(producto["precio_venta"]),
                     int(producto["costo_compra"] or 0)),
                )
                conexion.execute(
                    """
                    INSERT INTO tienda_inventario_mov
                        (administrador_id, negocio_id, producto_id, tipo, cantidad, costo_unitario, venta_id,
                         registrado_por, creado_en)
                    VALUES (?, ?, ?, 'venta', ?, ?, ?, ?, ?)
                    """,
                    (administrador_id, negocio_venta, producto_id, -cantidad, int(producto["costo_compra"] or 0),
                     venta["id"], usuario_id, ahora),
                )
                conexion.execute(
                    "UPDATE tienda_productos SET stock_actual = stock_actual - ? WHERE id = ?", (cantidad, producto_id)
                )
                stocks[producto_id] = int(producto["stock_actual"] or 0) - cantidad
            _aplicar_mayoreo(conexion, venta["id"], productos.values())

        total = int(conexion.execute(
            "SELECT COALESCE(SUM(cantidad * precio_unitario), 0) AS t FROM tienda_venta_items WHERE venta_id = ?",
            (venta["id"],),
        ).fetchone()["t"] or 0)
        pagado = int(venta["monto_pagado"] or 0)
        suma_pagos = sum(monto for _, monto in lista_pagos)
        if suma_pagos > total - pagado:
            saldo = max(0, total - pagado)
            raise TiendaError(f"Los pagos superan el saldo de la cuenta (${saldo:,}).".replace(",", "."))
        for metodo, monto in lista_pagos:
            conexion.execute(
                """
                INSERT INTO tienda_pagos
                    (venta_id, monto, metodo_pago, tipo_movimiento, concepto, fecha_registro, registrado_por)
                VALUES (?, ?, ?, 'pago', ?, ?, ?)
                """,
                (venta["id"], monto, metodo, "Venta tienda", ahora, usuario_id),
            )
        pagado += suma_pagos
        if total > 0 and pagado >= total:
            conexion.execute(
                "UPDATE tienda_ventas SET total = ?, monto_pagado = ?, estado = 'pagada', cerrada_en = ? WHERE id = ?",
                (total, pagado, ahora, venta["id"]),
            )
        else:
            conexion.execute(
                "UPDATE tienda_ventas SET total = ?, monto_pagado = ? WHERE id = ?", (total, pagado, venta["id"])
            )
        detalle = _detalle_venta(conexion, venta["id"])
        conexion.commit()
        return {"venta": detalle, "stocks": stocks}
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def cobrar_venta(administrador_id, usuario_id, venta_id, pagos, negocio_id=None):
    """Cobra (total o parcialmente, con pagos mixtos) el saldo de una cuenta abierta."""
    if not _leer_pagos(pagos):
        raise TiendaError("Indica cuánto se cobra y con qué método.")
    return guardar_o_cobrar_venta(administrador_id, usuario_id, items=None, negocio_id=negocio_id,
                                  venta_id=venta_id, pagos=pagos)


def anular_venta(administrador_id, usuario_id, venta_id, motivo, negocio_id=None):
    """Anula una venta sin borrar nada: devuelve el dinero neto por método y repone el stock."""
    motivo = (motivo or "").strip()[:180]
    if len(motivo) < 3:
        raise TiendaError("Escribe el motivo de la anulación (mínimo 3 caracteres).")
    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"tienda:{administrador_id}")
        venta = _venta_propia(conexion, administrador_id, venta_id, negocio_id)
        if venta["estado"] == "anulada":
            raise TiendaError("Esta venta ya fue anulada.")
        ahora = _ahora()
        netos = conexion.execute(
            """
            SELECT metodo_pago, COALESCE(SUM(monto), 0) AS neto FROM tienda_pagos
            WHERE venta_id = ? GROUP BY metodo_pago ORDER BY metodo_pago
            """,
            (venta["id"],),
        ).fetchall()
        for fila in netos:
            neto = int(fila["neto"] or 0)
            if neto > 0:
                conexion.execute(
                    """
                    INSERT INTO tienda_pagos
                        (venta_id, monto, metodo_pago, tipo_movimiento, concepto, fecha_registro, registrado_por)
                    VALUES (?, ?, ?, 'devolucion', ?, ?, ?)
                    """,
                    (venta["id"], -neto, fila["metodo_pago"], f"Anulación: {motivo}"[:180], ahora, usuario_id),
                )
        items = conexion.execute(
            "SELECT producto_id, SUM(cantidad) AS cantidad, MAX(costo_unitario) AS costo "
            "FROM tienda_venta_items WHERE venta_id = ? GROUP BY producto_id",
            (venta["id"],),
        ).fetchall()
        for item in items:
            cantidad = int(item["cantidad"] or 0)
            conexion.execute(
                """
                INSERT INTO tienda_inventario_mov
                    (administrador_id, negocio_id, producto_id, tipo, cantidad, costo_unitario, venta_id, nota,
                     registrado_por, creado_en)
                VALUES (?, ?, ?, 'anulacion', ?, ?, ?, ?, ?, ?)
                """,
                (administrador_id, venta["negocio_id"], item["producto_id"], cantidad, int(item["costo"] or 0),
                 venta["id"], motivo, usuario_id, ahora),
            )
            conexion.execute(
                "UPDATE tienda_productos SET stock_actual = stock_actual + ? WHERE id = ?",
                (cantidad, item["producto_id"]),
            )
        conexion.execute(
            """
            UPDATE tienda_ventas
            SET estado = 'anulada', anulada_por = ?, anulada_en = ?, motivo_anulacion = ?
            WHERE id = ?
            """,
            (usuario_id, ahora, motivo, venta["id"]),
        )
        detalle = _detalle_venta(conexion, venta["id"])
        conexion.commit()
        return detalle
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def obtener_venta(administrador_id, venta_id, negocio_id=None):
    conexion = obtener_conexion()
    try:
        venta = _venta_propia(conexion, administrador_id, venta_id, negocio_id)
        return _detalle_venta(conexion, venta["id"])
    finally:
        conexion.close()


def listar_ventas(administrador_id, negocio_id=None, estado=None, fecha=None, registrado_por=None, limite=60):
    """Ventas con sus ítems y pagos en tres consultas (sin N+1)."""
    params = [administrador_id]
    filtro = _filtro_negocio("tienda_ventas.negocio_id", negocio_id, params)
    if estado:
        filtro += " AND tienda_ventas.estado = ?"
        params.append(estado)
    if fecha:
        filtro += " AND substr(tienda_ventas.creado_en, 1, 10) = ?"
        params.append(fecha)
    if registrado_por:
        filtro += " AND tienda_ventas.registrado_por = ?"
        params.append(int(registrado_por))
    params.append(int(limite))
    conexion = obtener_conexion()
    try:
        ventas = conexion.execute(
            f"""
            SELECT tienda_ventas.*, negocios.nombre AS negocio, u.nombre AS registrado_por_nombre,
                   ua.nombre AS anulada_por_nombre
            FROM tienda_ventas
            JOIN negocios ON negocios.id = tienda_ventas.negocio_id
            LEFT JOIN usuarios u ON u.id = tienda_ventas.registrado_por
            LEFT JOIN usuarios ua ON ua.id = tienda_ventas.anulada_por
            WHERE tienda_ventas.administrador_id = ?{filtro}
            ORDER BY tienda_ventas.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        ids = [v["id"] for v in ventas]
        items, pagos = {}, {}
        if ids:
            marcas = ",".join("?" for _ in ids)
            for fila in conexion.execute(
                f"SELECT * FROM tienda_venta_items WHERE venta_id IN ({marcas}) ORDER BY id", ids
            ).fetchall():
                items.setdefault(fila["venta_id"], []).append(fila)
            for fila in conexion.execute(
                f"SELECT * FROM tienda_pagos WHERE venta_id IN ({marcas}) ORDER BY id", ids
            ).fetchall():
                pagos.setdefault(fila["venta_id"], []).append(fila)
    finally:
        conexion.close()
    return [_venta_dict(v, items.get(v["id"], []), pagos.get(v["id"], [])) for v in ventas]


def reservas_para_cuenta(administrador_id, negocio_id, fecha_iso):
    """Reservas activas del día del negocio, para ligar una cuenta de consumo."""
    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio("canchas.negocio_id", negocio_id, params)
    conexion = obtener_conexion()
    try:
        filas = conexion.execute(
            f"""
            SELECT reservas.id, reservas.hora, canchas.nombre AS cancha, canchas.negocio_id,
                   COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente
            FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
            WHERE canchas.administrador_id = ? AND reservas.fecha = ?
              AND reservas.estado IN ('confirmada', 'pendiente') AND COALESCE(reservas.es_bloqueo, 0) = 0{filtro}
            ORDER BY reservas.hora, canchas.nombre
            """,
            params,
        ).fetchall()
    finally:
        conexion.close()
    return [{"id": f["id"], "negocio_id": f["negocio_id"], "etiqueta": _etiqueta_reserva(f)} for f in filas]


def reserva_para_cuenta(administrador_id, reserva_id, negocio_id=None):
    """Reserva activa del operador para prellenar la cuenta de consumo, o None."""
    conexion = obtener_conexion()
    try:
        try:
            reserva = _reserva_propia(conexion, administrador_id, reserva_id, negocio_id)
        except TiendaError:
            return None
    finally:
        conexion.close()
    if reserva["estado"] not in ("confirmada", "pendiente"):
        return None
    return {"id": reserva["id"], "negocio_id": reserva["negocio_id"], "etiqueta": _etiqueta_reserva(reserva)}


# ----------------------------------------------------------------- caja y auditoría

def resumen_tienda_caja(conexion, administrador_id, fecha_iso, negocio_id=None, registrado_por=None):
    """Dinero de la tienda del día y alertas para el cierre de caja.

    Con ``registrado_por`` (empleado) solo cuenta lo que esa persona registró en su sede.
    """
    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio("tienda_ventas.negocio_id", negocio_id, params)
    if registrado_por:
        filtro += " AND tienda_pagos.registrado_por = ?"
        params.append(int(registrado_por))
    pagos = conexion.execute(
        f"""
        SELECT tienda_pagos.*, tienda_ventas.etiqueta, usuarios.nombre AS registrado_por_nombre
        FROM tienda_pagos
        JOIN tienda_ventas ON tienda_ventas.id = tienda_pagos.venta_id
        LEFT JOIN usuarios ON usuarios.id = tienda_pagos.registrado_por
        WHERE tienda_ventas.administrador_id = ? AND substr(tienda_pagos.fecha_registro, 1, 10) = ?{filtro}
        ORDER BY tienda_pagos.fecha_registro DESC, tienda_pagos.id DESC
        """,
        params,
    ).fetchall()
    movimientos = []
    for p in pagos:
        monto = int(p["monto"] or 0)
        es_devolucion = (p["tipo_movimiento"] or "pago") == "devolucion" or monto < 0
        movimientos.append({
            "id": p["id"],
            "venta_id": p["venta_id"],
            "hora_registro": (p["fecha_registro"] or "")[11:16],
            "etiqueta": p["etiqueta"] or "Mostrador",
            "metodo": metodo_pago_normalizado(p["metodo_pago"]),
            "concepto": p["concepto"] or ("Devolución" if es_devolucion else "Venta tienda"),
            "monto": abs(monto),
            "es_devolucion": es_devolucion,
            "registrado_por": p["registrado_por_nombre"] or "",
        })

    params = [administrador_id]
    filtro = _filtro_negocio("negocio_id", negocio_id, params)
    if registrado_por:
        filtro += " AND registrado_por = ?"
        params.append(int(registrado_por))
    abiertas = conexion.execute(
        f"""
        SELECT id, etiqueta, total, monto_pagado, creado_en FROM tienda_ventas
        WHERE administrador_id = ? AND estado = 'abierta'{filtro}
        ORDER BY creado_en
        """,
        params,
    ).fetchall()

    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio("negocio_id", negocio_id, params)
    if registrado_por:
        filtro += " AND (registrado_por = ? OR anulada_por = ?)"
        params += [int(registrado_por), int(registrado_por)]
    anuladas = conexion.execute(
        f"""
        SELECT id, etiqueta, total, motivo_anulacion, anulada_en FROM tienda_ventas
        WHERE administrador_id = ? AND estado = 'anulada' AND substr(anulada_en, 1, 10) = ?{filtro}
        ORDER BY anulada_en DESC
        """,
        params,
    ).fetchall()

    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio("h.negocio_id", negocio_id, params)
    if registrado_por:
        filtro += " AND h.usuario_id = ?"
        params.append(int(registrado_por))
    cambios = conexion.execute(
        f"""
        SELECT h.campo, h.valor_anterior, h.valor_nuevo, h.motivo, h.creado_en,
               p.nombre AS producto, u.nombre AS usuario
        FROM tienda_precio_historial h
        JOIN tienda_productos p ON p.id = h.producto_id
        LEFT JOIN usuarios u ON u.id = h.usuario_id
        WHERE h.administrador_id = ? AND substr(h.creado_en, 1, 10) = ?{filtro}
        ORDER BY h.creado_en DESC
        """,
        params,
    ).fetchall()
    return {
        "movimientos": movimientos,
        "cuentas_abiertas": [
            {"id": a["id"], "etiqueta": a["etiqueta"], "total": int(a["total"] or 0),
             "saldo": max(0, int(a["total"] or 0) - int(a["monto_pagado"] or 0)), "creado_en": a["creado_en"]}
            for a in abiertas
        ],
        "anuladas": [
            {"id": a["id"], "etiqueta": a["etiqueta"], "total": int(a["total"] or 0),
             "motivo": a["motivo_anulacion"], "hora": (a["anulada_en"] or "")[11:16]}
            for a in anuladas
        ],
        "cambios_precio": [
            {"producto": c["producto"], "campo": c["campo"], "anterior": int(c["valor_anterior"]),
             "nuevo": int(c["valor_nuevo"]), "motivo": c["motivo"] or "", "usuario": c["usuario"] or "",
             "hora": (c["creado_en"] or "")[11:16]}
            for c in cambios
        ],
    }


def resumen_utilidad(administrador_id, desde, hasta, negocio_id=None):
    """Utilidad bruta de la tienda entre dos fechas ISO (solo dueño).

    - ventas: total de ventas no anuladas creadas en el rango (precio congelado).
    - costo_mercancia: costo congelado de lo vendido en esas mismas ventas.
    - utilidad_bruta = ventas - costo_mercancia.
    - cobrado_neto: dinero que entró a caja por la tienda en el rango (pagos - devoluciones).
    """
    conexion = obtener_conexion()
    try:
        params = [administrador_id, desde, hasta]
        filtro = _filtro_negocio("v.negocio_id", negocio_id, params)
        fila = conexion.execute(
            f"""
            SELECT COALESCE(SUM(i.cantidad * i.precio_unitario), 0) AS ventas,
                   COALESCE(SUM(i.cantidad * i.costo_unitario), 0) AS costo,
                   COALESCE(SUM(i.cantidad), 0) AS unidades
            FROM tienda_venta_items i
            JOIN tienda_ventas v ON v.id = i.venta_id
            WHERE v.administrador_id = ? AND v.estado <> 'anulada'
              AND substr(v.creado_en, 1, 10) >= ? AND substr(v.creado_en, 1, 10) <= ?{filtro}
            """,
            params,
        ).fetchone()
        params = [administrador_id, desde, hasta]
        filtro = _filtro_negocio("v.negocio_id", negocio_id, params)
        dinero = conexion.execute(
            f"""
            SELECT COALESCE(SUM(CASE WHEN p.monto > 0 THEN p.monto ELSE 0 END), 0) AS ingresos,
                   COALESCE(SUM(CASE WHEN p.monto < 0 THEN -p.monto ELSE 0 END), 0) AS devoluciones
            FROM tienda_pagos p JOIN tienda_ventas v ON v.id = p.venta_id
            WHERE v.administrador_id = ?
              AND substr(p.fecha_registro, 1, 10) >= ? AND substr(p.fecha_registro, 1, 10) <= ?{filtro}
            """,
            params,
        ).fetchone()
        params = [administrador_id, desde, hasta]
        filtro = _filtro_negocio("v.negocio_id", negocio_id, params)
        por_producto = conexion.execute(
            f"""
            SELECT i.nombre_snapshot AS producto, SUM(i.cantidad) AS unidades,
                   SUM(i.cantidad * i.precio_unitario) AS ventas, SUM(i.cantidad * i.costo_unitario) AS costo
            FROM tienda_venta_items i
            JOIN tienda_ventas v ON v.id = i.venta_id
            WHERE v.administrador_id = ? AND v.estado <> 'anulada'
              AND substr(v.creado_en, 1, 10) >= ? AND substr(v.creado_en, 1, 10) <= ?{filtro}
            GROUP BY i.nombre_snapshot
            ORDER BY SUM(i.cantidad * i.precio_unitario) - SUM(i.cantidad * i.costo_unitario) DESC
            LIMIT 30
            """,
            params,
        ).fetchall()
    finally:
        conexion.close()
    ventas = int(fila["ventas"] or 0)
    costo = int(fila["costo"] or 0)
    ingresos = int(dinero["ingresos"] or 0)
    devoluciones = int(dinero["devoluciones"] or 0)
    utilidad = ventas - costo
    return {
        "ventas": ventas,
        "costo_mercancia": costo,
        "utilidad_bruta": utilidad,
        "margen": round(utilidad * 100 / ventas, 1) if ventas else 0,
        "unidades": int(fila["unidades"] or 0),
        "ingresos": ingresos,
        "devoluciones": devoluciones,
        "cobrado_neto": ingresos - devoluciones,
        "por_producto": [
            {"producto": p["producto"], "unidades": int(p["unidades"] or 0), "ventas": int(p["ventas"] or 0),
             "costo": int(p["costo"] or 0), "utilidad": int(p["ventas"] or 0) - int(p["costo"] or 0)}
            for p in por_producto
        ],
    }


def historial_precios(administrador_id, desde, hasta, negocio_id=None, limite=200):
    params = [administrador_id, desde, hasta]
    filtro = _filtro_negocio("h.negocio_id", negocio_id, params)
    params.append(int(limite))
    conexion = obtener_conexion()
    try:
        filas = conexion.execute(
            f"""
            SELECT h.*, p.nombre AS producto, u.nombre AS usuario, n.nombre AS negocio
            FROM tienda_precio_historial h
            JOIN tienda_productos p ON p.id = h.producto_id
            JOIN negocios n ON n.id = h.negocio_id
            LEFT JOIN usuarios u ON u.id = h.usuario_id
            WHERE h.administrador_id = ?
              AND substr(h.creado_en, 1, 10) >= ? AND substr(h.creado_en, 1, 10) <= ?{filtro}
            ORDER BY h.creado_en DESC, h.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    finally:
        conexion.close()
    return [
        {"producto": f["producto"], "negocio": f["negocio"], "campo": f["campo"],
         "anterior": int(f["valor_anterior"]), "nuevo": int(f["valor_nuevo"]), "motivo": f["motivo"] or "",
         "usuario": f["usuario"] or "", "fecha": (f["creado_en"] or "")[:16].replace("T", " ")}
        for f in filas
    ]


def historial_anulaciones(administrador_id, desde, hasta, negocio_id=None, limite=200):
    params = [administrador_id, desde, hasta]
    filtro = _filtro_negocio("v.negocio_id", negocio_id, params)
    params.append(int(limite))
    conexion = obtener_conexion()
    try:
        filas = conexion.execute(
            f"""
            SELECT v.id, v.etiqueta, v.total, v.motivo_anulacion, v.anulada_en, n.nombre AS negocio,
                   u.nombre AS anulada_por, r.nombre AS registrado_por
            FROM tienda_ventas v
            JOIN negocios n ON n.id = v.negocio_id
            LEFT JOIN usuarios u ON u.id = v.anulada_por
            LEFT JOIN usuarios r ON r.id = v.registrado_por
            WHERE v.administrador_id = ? AND v.estado = 'anulada'
              AND substr(v.anulada_en, 1, 10) >= ? AND substr(v.anulada_en, 1, 10) <= ?{filtro}
            ORDER BY v.anulada_en DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    finally:
        conexion.close()
    return [
        {"id": f["id"], "etiqueta": f["etiqueta"], "negocio": f["negocio"], "total": int(f["total"] or 0),
         "motivo": f["motivo_anulacion"] or "", "anulada_por": f["anulada_por"] or "",
         "registrado_por": f["registrado_por"] or "", "fecha": (f["anulada_en"] or "")[:16].replace("T", " ")}
        for f in filas
    ]
