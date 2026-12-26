"""Argentine sample files (pesos, Spanish), all fictitious: two statements for Finance and three documents for Docs.

    python tools/make_samples_ars.py [output folder]     # default: examples/ars

Finance
  - Resumen Banco Ficticio ARS.xlsx / .csv : bank statement, Jul-Dec 2026, DD/MM/YYYY, 1.234,56, Debit/Credit columns
  - Mercado Pago actividad ARS.csv          : wallet export with ";" separator and signed amounts
Docs
  - Contrato de alquiler - ejemplo.pdf, Poliza seguro auto - ejemplo.pdf, Reglamento del consorcio - ejemplo.docx
"""

from __future__ import annotations

import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "examples" / "ars"
START, END = date(2026, 7, 1), date(2026, 12, 20)
rng = random.Random(2026)


def ars(x: float) -> str:
    """1234567.8 -> 1.234.567,80"""
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def infl(d: date) -> float:
    """Prices go up ~2% a month from July."""
    return 1.02 ** ((d.year - 2026) * 12 + d.month - 7)


# ---------- Bank statement ----------

def bank_rows() -> list[tuple[date, str, float]]:
    rows: list[tuple[date, str, float]] = []
    d = START
    while d <= END:
        f = infl(d)
        if d.day == 1:
            rows.append((d, "SUELDO EMPRESA DEL SUR SA - HABERES", round(2_400_000 * f, 2)))
            rows.append((d, "ALQUILER DEPTO - TRANSF A INMOBILIARIA PALERMO", -round(650_000 * (1.06 if d.month >= 11 else 1), 2)))
        if d.day == 5:
            rows.append((d, "EXPENSAS CONSORCIO AV. CORRIENTES 4521", -round(118_000 * f, 2)))
            rows.append((d, "COMISION MANTENIMIENTO CUENTA", -round(9_800 * f, 2)))
        if d.day == 8:
            rows.append((d, "EDENOR - FACTURA", -round(rng.uniform(32_000, 58_000) * f, 2)))
            rows.append((d, "TELECOM PERSONAL - MOVIL E INTERNET", -round(41_500 * f, 2)))
        if d.day == 10:
            rows.append((d, "METROGAS - FACTURA", -round(rng.uniform(14_000, 39_000) * f, 2)))
            rows.append((d, "AYSA - AGUA", -round(12_300 * f, 2)))
            rows.append((d, "OSDE - CUOTA PREPAGA", -round(165_000 * f, 2)))
        if d.day == 12:
            rows.append((d, "NETFLIX.COM", -round(10_999 * f, 2)))
            rows.append((d, "SPOTIFY PREMIUM", -round(4_499 * f, 2)))
        if d.day == 15:
            rows.append((d, "MONOTRIBUTO ARCA - CATEGORIA C", -round(62_000 * f, 2)))
            rows.append((d, "DISNEY PLUS", -round(8_200 * f, 2)))
        if d.day == 20:
            rows.append((d, "TRANSFERENCIA A CVU MERCADO PAGO", -150_000.0))
        # everyday spending
        if rng.random() < 0.42:
            shop = rng.choice(["COTO SUC 112", "CARREFOUR MARKET", "DIA % TIENDA 845", "SUPERMERCADO VEA", "JUMBO UNICENTER"])
            rows.append((d, shop, -round(rng.uniform(9_000, 72_000) * f, 2)))
        if rng.random() < 0.22:
            rows.append((d, rng.choice(["PEDIDOSYA*BURGER JOINT", "RAPPI*SUSHI CLUB", "CAFE MARTINEZ", "PIZZERIA GUERRIN"]),
                         -round(rng.uniform(7_500, 34_000) * f, 2)))
        if rng.random() < 0.18:
            rows.append((d, rng.choice(["YPF ESTACION LIBERTADOR", "AXION ENERGY", "CARGA SUBE", "UBER *TRIP", "CABIFY"]),
                         -round(rng.uniform(3_000, 48_000) * f, 2)))
        if rng.random() < 0.06:
            rows.append((d, rng.choice(["FARMACITY", "MERCADO LIBRE*COMPRA", "CINEMARK PALERMO", "STEAM PURCHASE"]),
                         -round(rng.uniform(6_000, 95_000) * f, 2)))
        if rng.random() < 0.05:
            rows.append((d, "IMPUESTO LEY 25413 DEB/CRED", -round(rng.uniform(900, 4_200), 2)))
        d += timedelta(days=1)
    # one-offs
    rows += [
        (date(2026, 7, 18), "AEROLINEAS ARGENTINAS - PASAJE BARILOCHE", -486_000.0),
        (date(2026, 9, 3), "HONORARIOS - FACTURA C 0003", 420_000.0),
        (date(2026, 10, 22), "MERCADO LIBRE*HELADERA", -1_150_000.0),
        (date(2026, 12, 18), "AGUINALDO SEGUNDA CUOTA - EMPRESA DEL SUR SA", 1_120_000.0),
    ]
    rows.sort(key=lambda r: r[0])
    return rows


def write_bank(out: Path) -> tuple[int, float]:
    rows = bank_rows()
    balance = 1_500_000.0
    table = []
    for d, desc, amt in rows:
        balance += amt
        table.append((d, desc, -amt if amt < 0 else None, amt if amt > 0 else None, round(balance, 2)))

    # CSV the way Argentine home banking exports it
    with open(out / "Resumen Banco Ficticio ARS.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Banco Ficticio S.A. - Caja de ahorro en pesos N° 123-456789/0"])
        w.writerow(["Período: 01/07/2026 al 20/12/2026"])
        w.writerow([])
        w.writerow(["Fecha", "Concepto", "Débito", "Crédito", "Saldo"])
        for d, desc, deb, cred, bal in table:
            w.writerow([d.strftime("%d/%m/%Y"), desc, ars(deb) if deb else "", ars(cred) if cred else "", ars(bal)])

    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Movimientos"
    ws.append(["Banco Ficticio S.A. - Caja de ahorro en pesos N° 123-456789/0"])
    ws.append(["Período: 01/07/2026 al 20/12/2026 · Datos ficticios de ejemplo"])
    ws.append([])
    ws.append(["Fecha", "Concepto", "Débito", "Crédito", "Saldo"])
    for c in ws[4]:
        c.font = Font(bold=True)
    for d, desc, deb, cred, bal in table:
        ws.append([d, desc, deb, cred, bal])
        r = ws.max_row
        ws.cell(r, 1).number_format = "DD/MM/YYYY"
        for col in (3, 4, 5):
            ws.cell(r, col).number_format = '#,##0.00'
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 48
    for col in "CDE":
        ws.column_dimensions[col].width = 16
    wb.save(out / "Resumen Banco Ficticio ARS.xlsx")
    return len(table), sum(r[2] for r in rows)


# ---------- Mercado Pago ----------

def write_mercadopago(out: Path) -> int:
    rows: list[tuple[date, str, float]] = []
    d = START
    while d <= END:
        f = infl(d)
        if d.day == 20:
            rows.append((d, "Transferencia recibida de Banco Ficticio", 150_000.0))
        if rng.random() < 0.20:
            rows.append((d, rng.choice(["Pago en Rappi", "Pago en PedidosYa", "Pago QR Cafe del Barrio", "Pago en Burger King"]),
                         -round(rng.uniform(5_000, 26_000) * f, 2)))
        if rng.random() < 0.12:
            rows.append((d, "Recarga SUBE", -round(rng.choice([5_000, 8_000, 10_000]) * f, 2)))
        if rng.random() < 0.08:
            rows.append((d, rng.choice(["Pago QR Verduleria Don Pepe", "Pago en Dia", "Pago QR Carniceria La Esquina"]),
                         -round(rng.uniform(4_000, 22_000) * f, 2)))
        if rng.random() < 0.05:
            rows.append((d, rng.choice(["Transferencia enviada a Lucia Fernandez", "Transferencia recibida de Martin Gomez"]),
                         rng.choice([-1, 1]) * round(rng.uniform(8_000, 45_000), 2)))
        if d.day == 3:
            rows.append((d, "Pago Claro recarga", -round(6_000 * f, 2)))
        if d.day == 28:
            rows.append((d, "Rendimientos", round(rng.uniform(1_800, 4_500), 2)))
        d += timedelta(days=1)
    rows.sort(key=lambda r: r[0])
    with open(out / "Mercado Pago actividad ARS.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Fecha", "Descripción", "Monto", "Tipo de operación"])
        for d, desc, amt in rows:
            kind = "Ingreso" if amt > 0 else "Egreso"
            w.writerow([d.strftime("%d/%m/%Y"), desc, ars(amt), kind])
    return len(rows)


# ---------- Documents ----------

CONTRATO = [
    ("CONTRATO DE LOCACIÓN DE VIVIENDA", [
        "DOCUMENTO FICTICIO DE EJEMPLO. No es asesoramiento legal; nombres, montos y direcciones son inventados.",
        "En la Ciudad Autónoma de Buenos Aires, a los 15 días de julio de 2026, entre MARTA SUSANA RÍOS, DNI 14.555.222 "
        "(en adelante, LA LOCADORA), y JUAN MARTÍN FERREYRA, DNI 41.888.333 (en adelante, EL LOCATARIO), se celebra el "
        "presente contrato de locación sujeto a las siguientes cláusulas.",
    ]),
    ("PRIMERA - Objeto", [
        "LA LOCADORA da en locación a EL LOCATARIO el departamento ubicado en Av. Corrientes 4521, piso 6, depto. B, CABA, "
        "de dos ambientes, con cocina, baño y balcón, destinado exclusivamente a vivienda familiar.",
        "El inmueble se entrega en buen estado de conservación, con pintura nueva, y con el inventario detallado en el Anexo I "
        "(heladera, anafe de cuatro hornallas, termotanque de 80 litros y dos equipos de aire acondicionado).",
    ]),
    ("SEGUNDA - Plazo", [
        "El plazo de la locación es de veinticuatro (24) meses, desde el 1 de agosto de 2026 hasta el 31 de julio de 2028.",
        "Vencido el plazo, EL LOCATARIO deberá restituir el inmueble libre de ocupantes. La permanencia posterior no implica "
        "renovación tácita.",
    ]),
    ("TERCERA - Precio y forma de pago", [
        "El alquiler mensual inicial es de PESOS SEISCIENTOS CINCUENTA MIL ($ 650.000), pagadero por adelantado del 1 al 10 "
        "de cada mes mediante transferencia a la cuenta CBU 0000003100012345678901 de la inmobiliaria administradora.",
        "El pago fuera de término devengará un interés punitorio del 0,5% diario sobre el monto adeudado.",
    ]),
    ("CUARTA - Actualización", [
        "El precio se actualizará cada tres (3) meses según la variación del Índice de Precios al Consumidor (IPC) publicado "
        "por el INDEC para el trimestre anterior. La primera actualización se aplicará en el alquiler de noviembre de 2026.",
        "Ejemplo orientativo: si el IPC acumulado del trimestre fuera 6%, el alquiler pasaría de $ 650.000 a $ 689.000.",
    ]),
    ("QUINTA - Depósito en garantía", [
        "EL LOCATARIO entrega en este acto la suma de $ 650.000, equivalente a un mes de alquiler, como depósito en garantía. "
        "Será devuelto al finalizar el contrato, al valor del último mes de alquiler, dentro de los 30 días de la entrega de "
        "llaves, descontando deudas o daños comprobados.",
    ]),
    ("SEXTA - Expensas, servicios e impuestos", [
        "Las expensas ordinarias están a cargo de EL LOCATARIO; las extraordinarias, a cargo de LA LOCADORA.",
        "Los servicios de electricidad (Edenor), gas (Metrogas), agua (AySA) e internet están a cargo de EL LOCATARIO. "
        "El ABL y el impuesto inmobiliario están a cargo de LA LOCADORA.",
    ]),
    ("SÉPTIMA - Garantía", [
        "Garantiza las obligaciones de EL LOCATARIO un seguro de caución contratado con Aseguradora Ficticia S.A., "
        "póliza N° 778899, por el total de los alquileres del contrato.",
    ]),
    ("OCTAVA - Rescisión anticipada", [
        "EL LOCATARIO podrá rescindir el contrato en cualquier momento notificando a LA LOCADORA con treinta (30) días de "
        "anticipación. Si la rescisión ocurre durante el primer año, abonará una indemnización equivalente a un mes de alquiler; "
        "después del primer año, medio mes.",
    ]),
    ("NOVENA - Mascotas, mejoras y subalquiler", [
        "Se permite la tenencia de una mascota pequeña, siendo EL LOCATARIO responsable de los daños que cause.",
        "Queda prohibido subalquilar o ceder el contrato. Las mejoras requieren autorización escrita y quedarán a beneficio del "
        "inmueble sin derecho a compensación.",
    ]),
    ("DÉCIMA - Domicilios y jurisdicción", [
        "Las partes constituyen domicilio en los indicados y se someten a los tribunales ordinarios de la Ciudad Autónoma de "
        "Buenos Aires. Se firman dos ejemplares de un mismo tenor.",
    ]),
]

POLIZA = [
    ("PÓLIZA DE SEGURO AUTOMOTOR N° 4455-2026", [
        "DOCUMENTO FICTICIO DE EJEMPLO. Aseguradora, montos y condiciones son inventados.",
        "Aseguradora Ficticia S.A. · Asegurado: Juan Martín Ferreyra · Vigencia: 01/09/2026 al 31/08/2027 (renovación anual).",
        "Vehículo: Volkswagen Gol Trend 1.6 2019, dominio AD123BC, motor y chasis según certificado. Uso particular.",
    ]),
    ("1. Cobertura contratada: Terceros Completo Plus", [
        "Responsabilidad civil hacia terceros transportados y no transportados hasta $ 400.000.000 por acontecimiento.",
        "Robo o hurto total y parcial, incendio total y parcial, destrucción total por accidente (daño superior al 80% del valor).",
        "Cristales laterales, parabrisas y luneta sin franquicia, una reposición por año.",
        "Granizo: cubierto hasta $ 2.500.000 por evento, con un máximo de un evento por vigencia.",
    ]),
    ("2. Suma asegurada y premio", [
        "Suma asegurada del vehículo: $ 14.800.000, con actualización mensual automática según tabla de valores de mercado.",
        "Premio mensual: $ 98.500 con débito automático. El premio se ajusta cada tres meses.",
        "Descuento por buen conductor: 10% a partir de la segunda renovación sin siniestros.",
    ]),
    ("3. Franquicias", [
        "No hay franquicia para robo total, incendio total ni destrucción total.",
        "Daños parciales por accidente: NO cubiertos en este plan (sí en el plan Todo Riesgo con franquicia de $ 350.000).",
    ]),
    ("4. Asistencia mecánica y grúa", [
        "Remolque hasta 300 km por evento, con un máximo de 6 servicios por año, en todo el país y países limítrofes.",
        "Auxilio mecánico en ruta por batería, cubiertas o falta de combustible. Teléfono 0800-555-0199 las 24 horas.",
    ]),
    ("5. Qué hacer ante un siniestro", [
        "Denunciar el siniestro dentro de las 72 horas desde la app o el 0800. En caso de robo, presentar además la denuncia "
        "policial dentro de las 48 horas.",
        "Fotografiar los daños, la patente del otro vehículo y el lugar. No reconocer culpa ni firmar acuerdos sin consultar.",
    ]),
    ("6. Exclusiones principales", [
        "Conductor sin licencia habilitante o bajo efectos del alcohol por encima del límite legal.",
        "Uso comercial (aplicaciones de transporte o delivery) no declarado, participación en competencias o picadas.",
        "Daños por desgaste, fallas mecánicas o falta de mantenimiento.",
    ]),
]

REGLAMENTO = [
    ("Reglamento interno - Consorcio Av. Corrientes 4521", [
        "Documento ficticio de ejemplo. Aprobado en asamblea ordinaria del 12/03/2026."]),
    ("Expensas", [
        "Las expensas vencen el día 10 de cada mes. El pago fuera de término genera un interés punitorio del 4% mensual.",
        "Para septiembre de 2026 las expensas ordinarias de una unidad de dos ambientes son de $ 121.400.",
        "Se puede pagar por transferencia al CBU del consorcio o en efectivo en la administración (martes y jueves de 10 a 13).",
    ]),
    ("Ruidos y convivencia", [
        "Horario de descanso: de 22 a 8 h y de 14 a 16 h. En esos horarios no se permiten obras, mudanzas ni música fuerte.",
        "Las obras en unidades solo de lunes a viernes de 9 a 18 h, con aviso a la administración con 48 h de anticipación.",
    ]),
    ("Mascotas", [
        "Se permiten mascotas. En espacios comunes deben circular con correa y su dueño debe limpiar cualquier suciedad.",
    ]),
    ("SUM y terraza", [
        "El SUM se reserva con 7 días de anticipación en la administración. Costo de uso: $ 25.000 por evento más un depósito "
        "de $ 50.000 que se devuelve si no hay daños. Capacidad máxima: 30 personas. Horario hasta las 0 h.",
        "La terraza tiene parrilla de uso común; se reserva igual que el SUM y sin costo.",
    ]),
    ("Cocheras y bauleras", [
        "Las cocheras son de uso exclusivo de sus titulares. Prohibido guardar objetos fuera de las bauleras.",
        "Velocidad máxima en rampas: paso de hombre. Las bicicletas van en el bicicletero de planta baja.",
    ]),
    ("Residuos", [
        "Residuos húmedos en bolsa cerrada al cesto del palier, de 20 a 21 h. Reciclables en los contenedores verdes de planta baja.",
    ]),
]


def write_pdf(path: Path, sections: list[tuple[str, list[str]]], footer: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    story = []
    for i, (title, paras) in enumerate(sections):
        story.append(Paragraph(title, styles["Title"] if i == 0 else styles["Heading2"]))
        for p in paras:
            story.append(Paragraph(p, styles["BodyText"]))
            story.append(Spacer(1, 6))
        if i in (0, 4, 8):  # several pages, so answers can cite pages
            story.append(PageBreak())

    def on_page(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.drawString(2 * cm, 1.2 * cm, f"{footer} · Página {doc.page}")

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm,
                      title=path.stem).build(story, onFirstPage=on_page, onLaterPages=on_page)


def write_docx(path: Path, sections: list[tuple[str, list[str]]]) -> None:
    from docx import Document

    doc = Document()
    for i, (title, paras) in enumerate(sections):
        doc.add_heading(title, level=0 if i == 0 else 1)
        for p in paras:
            doc.add_paragraph(p)
    doc.save(str(path))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    n_bank, net = write_bank(OUT)
    n_mp = write_mercadopago(OUT)
    write_pdf(OUT / "Contrato de alquiler - ejemplo.pdf", CONTRATO, "Contrato de locación (ficticio)")
    write_pdf(OUT / "Poliza seguro auto - ejemplo.pdf", POLIZA, "Póliza automotor (ficticia)")
    write_docx(OUT / "Reglamento del consorcio - ejemplo.docx", REGLAMENTO)
    print(f"{OUT}: bank {n_bank} rows (net {ars(net)}), Mercado Pago {n_mp} rows, 3 documents")


if __name__ == "__main__":
    main()
