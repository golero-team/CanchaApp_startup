"""Vistas administrativas: reportes."""

import io
from datetime import date, timedelta

from flask import render_template, request, send_file, session

from CanchaApp.config import ahora_colombia, hoy_colombia
from CanchaApp.db.agenda import obtener_historial_turnos, obtener_ocupacion_por_franja
from CanchaApp.db.reportes import (
    comparar,
    enlace_whatsapp,
    grafico_ventas,
    obtener_cartera,
    obtener_reporte,
    texto_whatsapp,
)
from CanchaApp.security import requiere_dueno

from .common import _construir_analisis_canchas, _contexto_operador, _leer_filtros_reporte, admin_bp

MENSAJE_SOLO_DUENO = "Los reportes e historial completo son exclusivos del dueño."


def _datos_reporte(admin_id, analisis_sel_raw=""):
    """Todo lo que muestran la pantalla, el Excel y el PDF, con los mismos filtros."""
    f = _leer_filtros_reporte(admin_id)
    rango = f["rango"]
    cancha_id, negocio_id = f["cancha_id"], f["negocio_id"]

    reporte = obtener_reporte(admin_id, rango["desde"], rango["hasta"], rango["agrupar"], cancha_id, negocio_id)
    anterior = obtener_reporte(
        admin_id, rango["anterior"]["desde"], rango["anterior"]["hasta"], rango["agrupar"], cancha_id, negocio_id
    )
    cartera = obtener_cartera(admin_id, ahora_colombia(), cancha_id, negocio_id)
    ocupacion_franja = obtener_ocupacion_por_franja(admin_id, cancha_id, rango["desde"], rango["hasta"], negocio_id)

    # Rendimiento por cancha: sale del mismo reporte (sin filtro de cancha), no de un reporte por cancha.
    canchas_analisis = f["canchas_visibles"]
    por_cancha = reporte["por_cancha"]
    if cancha_id:
        por_cancha = obtener_reporte(admin_id, rango["desde"], rango["hasta"], rango["agrupar"], None, negocio_id)[
            "por_cancha"
        ]
    analisis_sel_id = None
    if str(analisis_sel_raw).isdigit():
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == int(analisis_sel_raw)), None)
    if not analisis_sel_id and cancha_id:
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == cancha_id), None)
    if not analisis_sel_id and canchas_analisis:
        activas = [c for c in canchas_analisis if c["activa"]]
        analisis_sel_id = (activas or canchas_analisis)[0]["id"]
    analisis_canchas = _construir_analisis_canchas(
        admin_id, canchas_analisis, rango["modo"], rango["periodo"], analisis_sel_id,
        desde=rango["desde"], hasta=rango["hasta"], por_cancha=por_cancha,
    )

    # Gráficos: el período elegido y el año completo (mes a mes).
    anio = rango["hasta"][:4]
    if rango["modo"] == "anio":
        reporte_anio = reporte
    else:
        reporte_anio = obtener_reporte(admin_id, f"{anio}-01-01", f"{anio}-12-31", "mes", cancha_id, negocio_id)

    texto = texto_whatsapp(reporte, rango["etiqueta"], f["alcance"], cartera)
    return {
        **f,
        "reporte": reporte,
        "anterior": anterior,
        "comparacion": comparar(reporte, anterior),
        "cartera": cartera,
        "ocupacion_franja": ocupacion_franja,
        "analisis_canchas": analisis_canchas,
        "grafico_periodo": grafico_ventas(reporte["serie"], reporte["agrupar"]) if rango["modo"] != "anio" else None,
        "grafico_anio": grafico_ventas(reporte_anio["serie"], "mes"),
        "anio_grafico": anio,
        "whatsapp_texto": texto,
        "whatsapp_url": enlace_whatsapp(texto),
    }


def _params_filtros(d):
    """Parámetros de URL que reproducen el reporte (pantalla, Excel y PDF)."""
    r = d["rango"]
    params = {"modo": r["modo"], "negocio_id": d["negocio_id"] or None, "cancha_id": d["cancha_id"] or None}
    if r["modo"] == "rango":
        params.update(desde=r["desde"], hasta=r["hasta"])
    else:
        params["periodo"] = r["periodo"]
    return params


@admin_bp.route("/administrador/reportes")
@requiere_dueno(destino_error="inicio.inicio", mensaje=MENSAJE_SOLO_DUENO)
def ver_reportes_admin():
    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    d = _datos_reporte(admin_id, request.args.get("analisis_cancha", "").strip())

    # ---- Historial detallado de canchas y turnos (Hoy / Última semana / Por semana / Día) ----
    hoy_d = hoy_colombia()
    hist_cancha = request.args.get("hist_cancha", "").strip()
    hist_cancha_id = int(hist_cancha) if hist_cancha.isdigit() else None
    hist_rango = request.args.get("hist_rango", "hoy").strip()
    if hist_rango == "semana":
        sem = request.args.get("hist_semana", "").strip()
        try:
            anio, num_sem = sem.split("-W")
            lunes = date.fromisocalendar(int(anio), int(num_sem), 1)
        except (ValueError, AttributeError):
            lunes = hoy_d - timedelta(days=hoy_d.weekday())
        hist_desde = lunes.isoformat()
        hist_hasta = (lunes + timedelta(days=6)).isoformat()
    elif hist_rango == "dia":
        hist_desde = hist_hasta = request.args.get("hist_dia", hoy_d.isoformat()).strip() or hoy_d.isoformat()
    elif hist_rango == "ultima_semana":
        hist_desde = (hoy_d - timedelta(days=6)).isoformat()
        hist_hasta = hoy_d.isoformat()
    else:
        hist_rango = "hoy"
        hist_desde = hist_hasta = hoy_d.isoformat()
    historial = obtener_historial_turnos(
        admin_id, hist_cancha_id or d["cancha_id"], hist_desde, hist_hasta, d["negocio_id"]
    )

    return render_template(
        "admin_reportes.html",
        **d,
        cancha_id_sel=d["cancha_id"],
        negocio_id_sel=d["negocio_id"],
        modo=d["rango"]["modo"],
        periodo=d["rango"]["periodo"],
        filtros=_params_filtros(d),
        historial=historial,
        hist_rango=hist_rango,
        hist_cancha_id=hist_cancha_id,
        hist_desde=hist_desde,
        hist_hasta=hist_hasta,
        hist_semana=request.args.get("hist_semana", ""),
        hist_dia=request.args.get("hist_dia", hoy_d.isoformat()),
        hoy_iso=hoy_d.isoformat(),
    )


def _exportado_por():
    return f"{session.get('usuario_nombre') or 'Dueño'} · {ahora_colombia().strftime('%Y-%m-%d %H:%M')}"


def _nombre_archivo(d, extension):
    return f"golero_reporte_{d['rango']['periodo']}.{extension}"


def _nombre_serie(agrupar):
    return {"hora": "Hora", "mes": "Mes"}.get(agrupar, "Día")


@admin_bp.route("/administrador/reportes/exportar.xlsx")
@requiere_dueno(destino_error="inicio.inicio", mensaje=MENSAJE_SOLO_DUENO)
def exportar_reporte_excel():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    d = _datos_reporte(admin_id, request.args.get("analisis_cancha", "").strip())
    rep, rango, caja = d["reporte"], d["rango"], d["reporte"]["caja"]

    DINERO = '"$"#,##0'
    fondo_titulo = PatternFill("solid", fgColor="0D1B34")
    fondo_encabezado = PatternFill("solid", fgColor="1F3B63")
    fondo_seccion = PatternFill("solid", fgColor="E2E8F0")
    fondo_total = PatternFill("solid", fgColor="EEF2F7")
    blanco = Font(color="FFFFFF", bold=True)
    negrita = Font(bold=True)

    wb = Workbook()

    def hoja(titulo, nombre_hoja, primera=False):
        ws = wb.active if primera else wb.create_sheet()
        ws.title = nombre_hoja[:31]
        ws.append([f"Golero · {titulo}"])
        ws["A1"].font = Font(size=14, bold=True, color="FFFFFF")
        ws["A1"].fill = fondo_titulo
        ws.append([f"{d['alcance']} · {rango['etiqueta']} · Exportado por {_exportado_por()}"])
        ws["A2"].font = Font(color="475569", bold=True)
        ws.append([])
        return ws

    def encabezado(ws, columnas, anchos):
        ws.append(columnas)
        for i, ancho in enumerate(anchos, start=1):
            celda = ws.cell(row=ws.max_row, column=i)
            celda.fill = fondo_encabezado
            celda.font = blanco
            celda.alignment = Alignment(horizontal="center", wrap_text=True)
            ws.column_dimensions[celda.column_letter].width = ancho
        ws.freeze_panes = f"A{ws.max_row + 1}"

    def fila(ws, valores, dinero=(), total=False):
        ws.append(valores)
        for i in range(1, len(valores) + 1):
            celda = ws.cell(row=ws.max_row, column=i)
            if i - 1 in dinero:
                celda.number_format = DINERO
            if total:
                celda.font = negrita
                celda.fill = fondo_total

    def seccion(ws, texto):
        ws.append([texto])
        ws.cell(row=ws.max_row, column=1).font = negrita
        for i in range(1, 4):
            ws.cell(row=ws.max_row, column=i).fill = fondo_seccion

    # 1) Resumen
    ws = hoja("Resumen del reporte", "Resumen", primera=True)
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 20
    ws.column_dimensions["C"].width = 44
    seccion(ws, "LO VENDIDO (por fecha de la reserva)")
    fila(ws, ["Alquileres", rep["total_alquileres"]])
    fila(ws, ["Canceladas", rep["total_canceladas"]])
    fila(ws, ["No asistió", rep["total_inasistencias"]])
    fila(ws, ["Vendido (total generado)", rep["total_ingresos"]], dinero=(1,))
    fila(ws, ["Cobrado de esas reservas", rep["total_cobrado"]], dinero=(1,))
    fila(ws, ["Pendiente por cobrar de esas reservas", rep["total_pendiente"]], dinero=(1,))
    ws.append([])
    seccion(ws, "CAJA (por fecha del pago)")
    for item in rep["desglose_metodos"]:
        fila(ws, [item["metodo"], item["total"]], dinero=(1,))
    fila(ws, ["Ingresos", caja["ingresos"]], dinero=(1,), total=True)
    fila(ws, ["Devoluciones", -caja["devoluciones"]], dinero=(1,))
    if caja["gastos"] is None:
        fila(ws, ["Gastos", "—", "Los gastos no se reparten por cancha"])
    else:
        fila(ws, ["Gastos", -caja["gastos"]], dinero=(1,))
    fila(ws, ["CAJA NETA", caja["neta"], "Ingresos − devoluciones − gastos"], dinero=(1,), total=True)
    if caja["historico"]:
        fila(ws, ["Incluye pagos sin fecha de pago (No especificado)", caja["historico"],
                  "Se cuentan el día de la reserva"], dinero=(1,))
    ws.append([])
    seccion(ws, f"COMPARACIÓN CON {d['rango']['anterior']['etiqueta'].upper()}")
    fila(ws, ["Cifra", "Este período", "Período anterior", "Variación"])
    for c in d["comparacion"]:
        fila(ws, [c["nombre"], c["actual"], c["anterior"],
                  "—" if c["variacion"] is None else f"{c['variacion']:+d}%"],
             dinero=(1, 2) if c["dinero"] else ())
    ws.append([])
    if rep["mejor"]:
        fila(ws, [f"Mejor {_nombre_serie(rep['agrupar']).lower()}", rep["mejor"]["total"], rep["mejor"]["clave"]],
             dinero=(1,))
    fila(ws, ["Deuda de clientes hoy (todas las fechas)", d["cartera"]["total"],
              f"{d['cartera']['n_clientes']} cliente(s) · {d['cartera']['n_turnos']} turno(s)"], dinero=(1,))

    # 2) Serie por día / mes / hora
    nombre = _nombre_serie(rep["agrupar"])
    ws = hoja(f"Resumen por {nombre.lower()}", f"Por {nombre.lower()}")
    con_caja = rep["agrupar"] != "hora"
    cols = [nombre, "Alquileres", "Vendido", "Cobrado", "Pendiente"]
    if con_caja:
        cols += [m["metodo"] for m in rep["desglose_metodos"]] + ["Ingresos", "Devoluciones", "Gastos", "Caja neta"]
    encabezado(ws, cols, [12] + [14] * (len(cols) - 1))
    dinero = tuple(range(2, len(cols)))
    totales = [0] * (len(cols) - 1)
    for x in rep["serie"]:
        valores = [x["alquileres"], x["total"], x["cobrado"], x["pendiente"]]
        if con_caja:
            valores += [x["metodos"][m["metodo"]] for m in rep["desglose_metodos"]]
            valores += [x["ingresos"], x["devoluciones"], x["gastos"], x["neta"]]
        totales = [a + b for a, b in zip(totales, valores)]
        fila(ws, [x["clave"]] + valores, dinero=dinero)
    fila(ws, ["TOTAL"] + totales, dinero=dinero, total=True)

    # 3) Por cancha
    ws = hoja("Por cancha", "Por cancha")
    encabezado(ws, ["Cancha", "Alquileres", "Vendido", "Cobrado", "Pendiente"], [36, 12, 16, 16, 16])
    for c in rep["por_cancha"]:
        fila(ws, [c["cancha"], c["total_alquileres"], c["total_ingresos"], c["total_cobrado"], c["total_pendiente"]],
             dinero=(2, 3, 4))

    # 4) Por cliente
    ws = hoja("Por cliente", "Por cliente")
    encabezado(ws, ["Cliente", "Teléfono", "Alquileres", "No asistió", "Vendido", "Cobrado", "Pendiente"],
               [30, 16, 12, 12, 16, 16, 16])
    for c in rep["por_cliente"]:
        fila(ws, [c["cliente"], c["telefono"], c["alquileres"], c["inasistencias"], c["total"], c["cobrado"],
                  c["pendiente"]], dinero=(4, 5, 6))

    # 5) Reservas
    ws = hoja("Reservas del período", "Reservas")
    encabezado(ws, ["Fecha", "Hora", "Cancha", "Cliente", "Estado", "Pago", "Precio", "Cobrado", "Pendiente"],
               [12, 8, 30, 26, 12, 12, 14, 14, 14])
    for r in rep["reservas"]:
        fila(ws, [r["fecha"], r["hora"], r["cancha"], r["cliente"], r["estado"], r["estado_pago"].capitalize(),
                  r["precio"], r["cobrado"], r["pendiente"]], dinero=(6, 7, 8))

    # 6) Gastos
    ws = hoja("Gastos", "Gastos")
    encabezado(ws, ["Fecha", "Concepto", "Negocio", "Método", "Registró", "Monto"], [12, 34, 22, 14, 18, 14])
    for g in rep["gastos"]:
        fila(ws, [g["fecha"], g["concepto"], g["negocio"], g["metodo"], g["registrado_por"], g["monto"]], dinero=(5,))
    if rep["gastos"]:
        fila(ws, ["TOTAL", "", "", "", "", caja["gastos"]], dinero=(5,), total=True)

    # 7) Cartera
    ws = hoja("Deuda de clientes hoy (todas las fechas)", "Cartera")
    encabezado(ws, ["Cliente", "Teléfono", "Fecha", "Hora", "Cancha", "Precio", "Debe"], [28, 16, 12, 8, 30, 14, 14])
    for c in d["cartera"]["clientes"]:
        for t in c["turnos"]:
            fila(ws, [c["cliente"], c["telefono"], t["fecha"], t["hora"], t["cancha"], t["precio"], t["saldo"]],
                 dinero=(5, 6))
    fila(ws, ["TOTAL", "", "", "", "", "", d["cartera"]["total"]], dinero=(6,), total=True)

    # 8) Ocupación por franja
    ws = hoja("Ocupación por franja horaria", "Ocupación por hora")
    encabezado(ws, ["Hora", "Reservas", "Facturado"], [10, 12, 16])
    for o in d["ocupacion_franja"]:
        fila(ws, [o["hora"], o["reservas"], int(o["ingresos"] or 0)], dinero=(2,))

    # 9) Horas muertas por cancha
    ws = hoja("Horas muertas por cancha", "Horas muertas")
    encabezado(ws, ["Cancha", "Ocupación", "Horas sin ventas"], [30, 12, 80])
    for t in d["analisis_canchas"]["tarjetas"]:
        fila(ws, [t["cancha"]["nombre"], f"{t['ocupacion']}%", ", ".join(a["hora"] for a in t["horas_muertas"])])

    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    return send_file(
        salida,
        as_attachment=True,
        download_name=_nombre_archivo(d, "xlsx"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@admin_bp.route("/administrador/reportes/exportar.pdf")
@requiere_dueno(destino_error="inicio.inicio", mensaje=MENSAJE_SOLO_DUENO)
def exportar_reporte_pdf():
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from CanchaApp.media import formatear_precio as plata

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    d = _datos_reporte(admin_id, request.args.get("analisis_cancha", "").strip())
    rep, rango, caja = d["reporte"], d["rango"], d["reporte"]["caja"]

    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=letter, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36,
                            title="Golero · Reporte")
    estilos = getSampleStyleSheet()
    el = []

    def tabla(filas, anchos, color="#0D1B34"):
        t = Table(filas, colWidths=anchos, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(color)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E4")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FB")]),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        el.append(t)
        el.append(Spacer(1, 12))

    def titulo(texto):
        el.append(Paragraph(escape(texto), estilos["Heading3"]))

    el.append(Paragraph("Golero · Reporte", estilos["Title"]))
    el.append(Paragraph(
        f"<b>{escape(d['alcance'])}</b> · {escape(rango['etiqueta'])}<br/>Exportado por {escape(_exportado_por())}",
        estilos["Normal"],
    ))
    el.append(Spacer(1, 10))

    titulo("Lo vendido (por fecha de la reserva)")
    tabla([
        ["Cifra", "Valor"],
        ["Alquileres", str(rep["total_alquileres"])],
        ["Canceladas", str(rep["total_canceladas"])],
        ["No asistió", str(rep["total_inasistencias"])],
        ["Vendido (total generado)", plata(rep["total_ingresos"])],
        ["Cobrado de esas reservas", plata(rep["total_cobrado"])],
        ["Pendiente por cobrar", plata(rep["total_pendiente"])],
    ], [300, 200])

    titulo("Caja (por fecha del pago)")
    filas = [["Concepto", "Valor"]] + [[m["metodo"], plata(m["total"])] for m in rep["desglose_metodos"]]
    filas += [["Ingresos", plata(caja["ingresos"])], ["Devoluciones", "-" + plata(caja["devoluciones"])],
              ["Gastos", "No aplica por cancha" if caja["gastos"] is None else "-" + plata(caja["gastos"])],
              ["CAJA NETA", plata(caja["neta"])]]
    tabla(filas, [300, 200], "#1F7A4D")

    titulo(f"Comparación con {rango['anterior']['etiqueta']}")
    filas = [["Cifra", "Este período", "Anterior", "Variación"]]
    for c in d["comparacion"]:
        fmt = plata if c["dinero"] else str
        filas.append([c["nombre"], fmt(c["actual"]), fmt(c["anterior"]),
                      "—" if c["variacion"] is None else f"{c['variacion']:+d}%"])
    tabla(filas, [170, 120, 120, 90])

    if rep["mejor"]:
        el.append(Paragraph(
            f"Mejor {_nombre_serie(rep['agrupar']).lower()}: <b>{escape(rep['mejor']['clave'])}</b> · "
            f"{plata(rep['mejor']['total'])}", estilos["Normal"]))
        el.append(Spacer(1, 10))

    if rep["por_cancha"]:
        titulo("Por cancha")
        tabla([["Cancha", "Alquileres", "Vendido", "Cobrado", "Pendiente"]] + [
            [Paragraph(escape(c["cancha"]), estilos["BodyText"]), str(c["total_alquileres"]),
             plata(c["total_ingresos"]), plata(c["total_cobrado"]), plata(c["total_pendiente"])]
            for c in rep["por_cancha"]
        ], [180, 70, 85, 85, 85])

    if rep["gastos"]:
        titulo("Gastos")
        tabla([["Fecha", "Concepto", "Método", "Monto"]] + [
            [g["fecha"], Paragraph(escape(g["concepto"]), estilos["BodyText"]), g["metodo"], plata(g["monto"])]
            for g in rep["gastos"]
        ], [70, 250, 90, 90])

    if d["cartera"]["clientes"]:
        titulo(f"Deuda de clientes hoy: {plata(d['cartera']['total'])}")
        tabla([["Cliente", "Teléfono", "Turnos", "Desde", "Debe"]] + [
            [Paragraph(escape(c["cliente"]), estilos["BodyText"]), c["telefono"], str(len(c["turnos"])),
             c["desde"], plata(c["saldo"])]
            for c in d["cartera"]["clientes"]
        ], [170, 90, 60, 80, 100], "#B45309")

    if rep["reservas"]:
        titulo(f"Reservas del período ({len(rep['reservas'])})")
        tabla([["Fecha", "Hora", "Cancha", "Cliente", "Pago", "Cobrado", "Pendiente"]] + [
            [r["fecha"], r["hora"], r["cancha"][:24], r["cliente"][:22], r["estado_pago"].capitalize(),
             plata(r["cobrado"]), plata(r["pendiente"])]
            for r in rep["reservas"]
        ], [62, 40, 122, 106, 58, 76, 76], "#0066EE")

    tarjetas = d["analisis_canchas"]["tarjetas"]
    if tarjetas:
        titulo("Horas muertas por cancha")
        tabla([["Cancha", "Ocupación", "Horas sin ventas"]] + [
            [Paragraph(escape(t["cancha"]["nombre"]), estilos["BodyText"]), f"{t['ocupacion']}%",
             Paragraph(", ".join(a["hora"] for a in t["horas_muertas"]) or "—", estilos["BodyText"])]
            for t in tarjetas
        ], [150, 70, 320])

    doc.build(el)
    salida.seek(0)
    return send_file(salida, as_attachment=True, download_name=_nombre_archivo(d, "pdf"), mimetype="application/pdf")
