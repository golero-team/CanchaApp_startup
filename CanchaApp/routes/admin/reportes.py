"""Vistas administrativas: reportes."""

import io
from datetime import date, timedelta

from flask import render_template, request, send_file

from CanchaApp.config import hoy_colombia
from CanchaApp.db.agenda import (
    obtener_historial_turnos,
    obtener_mapa_calor_horas_muertas,
    obtener_ocupacion_por_franja,
    obtener_reporte_ganancias,
)
from CanchaApp.db.negocios import obtener_negocios_por_administrador
from CanchaApp.media import formatear_precio
from CanchaApp.security import requiere_dueno

from .common import _construir_analisis_canchas, _contexto_operador, _leer_filtros_reporte, admin_bp


@admin_bp.route("/administrador/reportes")
@requiere_dueno(destino_error="inicio.inicio", mensaje="Los reportes e historial completo son exclusivos del dueño.")
def ver_reportes_admin():
    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    mis_canchas, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)

    # Ocupación por franja horaria (horas pico vs horas valle) en el rango elegido
    negocio_id_raw = request.args.get("negocio_id", "").strip()
    negocio_id = int(negocio_id_raw) if negocio_id_raw.isdigit() else None
    rango = request.args.get("rango", "").strip()
    if modo == "dia":
        desde = hasta = periodo
    else:
        desde = periodo + "-01"
        hasta = periodo + "-31"
        if rango == "3m":
            anio, num_mes = int(periodo[:4]), int(periodo[5:7])
            m0 = (anio * 12 + (num_mes - 1)) - 2
            desde = "%04d-%02d-01" % (m0 // 12, (m0 % 12) + 1)
            hasta = periodo + "-31"
    ocupacion_franja = obtener_ocupacion_por_franja(admin_id, cancha_id, desde, hasta, negocio_id)

    # ---- Fase 6.3: rendimiento y horas muertas por cancha individual ----
    canchas_analisis = [
        c for c in mis_canchas
        if not negocio_id or c["negocio_id"] == negocio_id
    ]
    analisis_raw = request.args.get("analisis_cancha", "").strip()
    analisis_sel_id = None
    if analisis_raw.isdigit():
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == int(analisis_raw)), None)
    # Si el filtro superior ya eligió una cancha, el análisis arranca en ella.
    if not analisis_sel_id and cancha_id:
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == cancha_id), None)
    if not analisis_sel_id and canchas_analisis:
        activas = [c for c in canchas_analisis if c["activa"]]
        analisis_sel_id = (activas or canchas_analisis)[0]["id"]
    analisis_canchas = _construir_analisis_canchas(
        admin_id, canchas_analisis, modo, periodo, analisis_sel_id
    )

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
    historial = obtener_historial_turnos(admin_id, hist_cancha_id or cancha_id, hist_desde, hist_hasta)

    return render_template(
        "admin_reportes.html",
        mis_canchas=mis_canchas,
        cancha_id_sel=cancha_id,
        nombre_cancha=nombre_cancha,
        modo=modo,
        periodo=periodo,
        reporte=reporte,
        analisis_canchas=analisis_canchas,
        negocios=obtener_negocios_por_administrador(admin_id),
        negocio_id_sel=negocio_id,
        rango=rango or "mes",
        ocupacion_franja=ocupacion_franja,
        historial=historial,
        hist_rango=hist_rango,
        hist_cancha_id=hist_cancha_id,
        hist_desde=hist_desde,
        hist_hasta=hist_hasta,
        hist_semana=request.args.get("hist_semana", ""),
        hist_dia=request.args.get("hist_dia", hoy_d.isoformat()),
        hoy_iso=hoy_d.isoformat(),
    )


@admin_bp.route("/administrador/reportes/exportar.xlsx")
@requiere_dueno(destino_error="inicio.inicio", mensaje="Los reportes e historial completo son exclusivos del dueño.")
def exportar_reporte_excel():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    _, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)
    calor = obtener_mapa_calor_horas_muertas(admin_id, cancha_id, periodo[:7])

    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen y Reservas"

    azul_fill = PatternFill("solid", fgColor="0D1B34")
    blanco_bold = Font(color="FFFFFF", bold=True)

    ws.append(["Golero — Reporte de Ganancias"])
    ws["A1"].font = Font(size=13, bold=True, color="0D1B34")
    ws.append(["Cancha:", nombre_cancha, "Periodo:", f"{modo.capitalize()} {periodo}"])
    ws.append([])
    ws.append(["Alquileres activos", reporte["total_alquileres"], "Canceladas", reporte["total_canceladas"]])
    ws.append(["No asistió (pagos retenidos)", reporte.get("total_inasistencias", 0)])
    ws.append(["Total generado", formatear_precio(reporte["total_ingresos"])])
    ws.append(["Cobrado (pagado + abonos)", formatear_precio(reporte["total_cobrado"])])
    ws.append(["Pendiente por cobrar", formatear_precio(reporte["total_pendiente"])])
    ws.append([])
    ws.append(["Desglose real por método de pago (reserva_pagos)"])
    for item in reporte.get("desglose_metodos", []):
        ws.append([item["metodo"], formatear_precio(item["total"])])
    ws.append([])

    encabezados = ["Fecha", "Hora", "Cancha", "Cliente", "Pago", "Precio", "Cobrado", "Pendiente"]
    ws.append(encabezados)
    fila_enc = ws.max_row
    for col_idx in range(1, len(encabezados) + 1):
        celda = ws.cell(row=fila_enc, column=col_idx)
        celda.fill = azul_fill
        celda.font = blanco_bold

    for r in reporte["reservas"]:
        ws.append([
            r["fecha"],
            r["hora"],
            r["cancha"],
            r["cliente"],
            r["estado_pago"].capitalize(),
            formatear_precio(r["precio"]),
            formatear_precio(r["cobrado"]),
            formatear_precio(r["pendiente"]),
        ])

    for col in ("A", "B", "C", "D", "E", "F", "G", "H"):
        ws.column_dimensions[col].width = 18

    # Segunda hoja: Horas muertas del mes
    ws2 = wb.create_sheet("Horas muertas")
    ws2.append(["Día", "Hora", "Ocupación %", "Alquileres", "Capacidad"])
    for col_idx in range(1, 6):
        c = ws2.cell(row=1, column=col_idx)
        c.fill = azul_fill
        c.font = blanco_bold
    for h in calor["horas_muertas"]:
        ws2.append([h["dia_nombre"], h["hora"], f"{h['pct']}%", h["usados"], h["capacidad"]])
    for col in ("A", "B", "C", "D", "E"):
        ws2.column_dimensions[col].width = 16

    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    return send_file(
        salida,
        as_attachment=True,
        download_name=f"golero_reporte_{periodo}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@admin_bp.route("/administrador/reportes/exportar.pdf")
@requiere_dueno(destino_error="inicio.inicio", mensaje="Los reportes e historial completo son exclusivos del dueño.")
def exportar_reporte_pdf():
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    _, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)
    calor = obtener_mapa_calor_horas_muertas(admin_id, cancha_id, periodo[:7])

    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=letter, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    estilos = getSampleStyleSheet()
    elementos = []

    elementos.append(Paragraph("Golero — Reporte de Ganancias y Control", estilos["Title"]))
    elementos.append(Paragraph(f"Establecimiento: <b>{nombre_cancha}</b> | Periodo: <b>{modo.capitalize()} {periodo}</b>", estilos["Normal"]))
    elementos.append(Spacer(1, 12))

    resumen_datos = [
        ["Métrica", "Valor"],
        ["Canchas alquiladas (activas)", str(reporte["total_alquileres"])],
        ["Reservas canceladas", str(reporte["total_canceladas"])],
        ["No asistió (pagos retenidos)", str(reporte.get("total_inasistencias", 0))],
        ["Total generado", formatear_precio(reporte["total_ingresos"])],
        ["Cobrado (pagado + abonos)", formatear_precio(reporte["total_cobrado"])],
        ["Pendiente por cobrar", formatear_precio(reporte["total_pendiente"])],
    ]
    tabla_res = Table(resumen_datos, colWidths=[260, 180])
    tabla_res.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0D1B34")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E4")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FB")]),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.append(tabla_res)
    elementos.append(Spacer(1, 12))
    elementos.append(Paragraph("Cierre de caja por método de pago", estilos["Heading3"]))
    filas_met = [["Método", "Total cobrado"]]
    for item in reporte.get("desglose_metodos", []):
        filas_met.append([item["metodo"], formatear_precio(item["total"])])
    tabla_met = Table(filas_met, colWidths=[260, 180])
    tabla_met.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#FF6B00")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E4")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FB")]),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.append(tabla_met)
    elementos.append(Spacer(1, 16))

    if reporte["reservas"]:
        elementos.append(Paragraph("Detalle de reservas activas", estilos["Heading3"]))
        filas_det = [["Fecha", "Hora", "Cancha", "Cliente", "Pago", "Cobrado", "Pendiente"]]
        for r in reporte["reservas"][:60]:
            filas_det.append([
                r["fecha"],
                r["hora"],
                r["cancha"][:22],
                r["cliente"][:20],
                r["estado_pago"].capitalize(),
                formatear_precio(r["cobrado"]),
                formatear_precio(r["pendiente"]),
            ])
        tabla_det = Table(filas_det, colWidths=[68, 44, 118, 102, 60, 74, 74])
        tabla_det.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0066EE")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E4")),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        elementos.append(tabla_det)
        elementos.append(Spacer(1, 14))

    elementos.append(Paragraph(f"Horas muertas del mes ({calor['mes']})", estilos["Heading3"]))
    filas_hm = [["Día", "Hora", "Ocupación", "Alquileres"]]
    for h in calor["horas_muertas"]:
        filas_hm.append([h["dia_nombre"], h["hora"], f"{h['pct']}%", f"{h['usados']}/{h['capacidad']}"])
    tabla_hm = Table(filas_hm, colWidths=[120, 80, 100, 100])
    tabla_hm.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0D1B34")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E4")),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    elementos.append(tabla_hm)

    doc.build(elementos)
    salida.seek(0)
    return send_file(
        salida,
        as_attachment=True,
        download_name=f"golero_reporte_{periodo}.pdf",
        mimetype="application/pdf",
    )
