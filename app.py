import re
import time
import subprocess
import sys
import html
import pandas as pd
import streamlit as st
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

st.set_page_config(page_title="Rastreador LATAM Cargo - Oficial", layout="wide")

# --- INSTALACIÓN AUTOMÁTICA DE PLAYWRIGHT PARA STREAMLIT CLOUD ---
@st.cache_resource
def instalar_playwright():
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
    except Exception as e:
        print(f"Error instalando navegador: {e}")

instalar_playwright()

st.title("📦 Sistema de Monitoreo de Carga Aérea - LATAM Cargo")
st.write("Monitoreo rápido en tiempo real directamente desde el portal oficial de LATAM Cargo.")

if "guias_db" not in st.session_state:
    st.session_state.guias_db = {}

if "input_guia" not in st.session_state:
    st.session_state.input_guia = ""

# --- FASE 1: INGRESO Y VALIDACIÓN DE GUÍA ---
st.subheader("1. Ingrese Número de Guía")

col1, col2 = st.columns([3, 1])
with col1:
    numero_guia = st.text_input(
        "Número de Guía (Formato XXX-XXXXXXXX):",
        value=st.session_state.input_guia,
        placeholder="XXX-XXXXXXXX",
        key="widget_guia"
    )

with col2:
    st.write(" ")
    st.write(" ")
    boton_agregar = st.button("➕ Agregar a Monitoreo")

patron_guia = r"^\d{3}-\d{8}$"

if boton_agregar:
    guia_limpia = numero_guia.strip()
    if re.match(patron_guia, guia_limpia):
        if guia_limpia not in st.session_state.guias_db:
            st.session_state.guias_db[guia_limpia] = {
                "Estado": "Pendiente",
                "Origen": "Pendiente",
                "Destino": "Pendiente",
                "Vuelos": "Pendiente",
                "ETD": "Pendiente",
                "ETA": "Pendiente",
                "Piezas": "Pendiente",
                "Última Consulta": "Sin consultar"
            }
            st.session_state.input_guia = ""
            st.success(f"Guía {guia_limpia} agregada correctamente.")
            st.rerun()
        else:
            st.warning("Esta guía ya está registrada en la lista.")
    else:
        st.error("❌ Formato incorrecto. Ejemplo válido: 045-56598360")

# --- FUNCIONES DE EXTRACCIÓN RÁPIDA ---
def _hora_actual_lima():
    try:
        zona_horaria = ZoneInfo("America/Lima")
        return datetime.now(zona_horaria).strftime("%H:%M:%S")
    except Exception:
        return datetime.now().strftime("%H:%M:%S")

def _consultar_en_pagina(page, guia):
    prefijo, correlativo = guia.split("-")
    url = "https://www.latamcargo.com/es/trackshipment"
    hora_consulta = _hora_actual_lima()

    resultado = {
        "Estado": "No encontrado",
        "Origen": "N/D",
        "Destino": "N/D",
        "Vuelos": "N/D",
        "ETD": "N/D",
        "ETA": "N/D",
        "Piezas": "N/D",
        "Última Consulta": hora_consulta
    }

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(1000)

        try:
            inputs = page.locator('input')
            if inputs.count() >= 2:
                inputs.nth(0).fill(prefijo)
                inputs.nth(1).fill(correlativo)
        except Exception:
            pass

        try:
            page.click('button:has-text("Buscar"), button[type="submit"]', timeout=4000)
        except Exception:
            page.keyboard.press("Enter")

        page.wait_for_timeout(2800)

        datos_tabla = page.evaluate("""() => {
            const rows = document.querySelectorAll('tr, .row, .table-row');
            const results = [];
            rows.forEach(row => {
                const cols = row.querySelectorAll('td, th, div');
                const texts = Array.from(cols).map(c => c.innerText.trim()).filter(t => t.length > 0);
                if (texts.length >= 3) {
                    results.push(texts);
                }
            });
            return results;
        }""")

        texto_completo = page.inner_text("body")

        if "Entregado" in texto_completo or "Delivered" in texto_completo:
            resultado["Estado"] = "✅ Entregado"
        elif "En tránsito" in texto_completo or "Transit" in texto_completo:
            resultado["Estado"] = "✈️ En tránsito"
        elif "Recibido" in texto_completo:
            resultado["Estado"] = "📦 Recibido"
        else:
            resultado["Estado"] = "📋 Procesado"

        for fila in datos_tabla:
            for item in fila:
                if item in ["MIA", "LIM", "SCL", "UIO", "BOG", "EZE", "JFK", "VVI", "MDE"]:
                    if resultado["Origen"] == "N/D":
                        resultado["Origen"] = item
                    elif resultado["Destino"] == "N/D" and item != resultado["Origen"]:
                        resultado["Destino"] = item

                elif re.match(r'^[A-Z0-9]{2,3}[\-\s]?\d{3,4}$', item, re.IGNORECASE):
                    resultado["Vuelos"] = item.upper()

                elif re.search(r'\d{1,2}[\-\/][A-Za-z]{3}[\-\/]\d{4}\s\d{2}:\d{2}', item):
                    if resultado["ETD"] == "N/D":
                        resultado["ETD"] = item
                    elif resultado["ETA"] == "N/D":
                        resultado["ETA"] = item

                elif item.isdigit() and 0 < int(item) < 10000 and resultado["Piezas"] == "N/D":
                    resultado["Piezas"] = item

        if resultado["ETD"] == "N/D":
            fechas_encontradas = re.findall(r'\d{1,2}[\-\/][A-Za-z]{3}[\-\/]\d{4}\s\d{2}:\d{2}', texto_completo)
            if len(fechas_encontradas) >= 1:
                resultado["ETD"] = fechas_encontradas[0]
            if len(fechas_encontradas) >= 2:
                resultado["ETA"] = fechas_encontradas[1]

        return resultado

    except Exception as e:
        resultado["Estado"] = f"Error: {str(e)[:30]}"
        return resultado

def consultar_lote_latam(guias):
    resultados = {}
    if not guias:
        return resultados

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-images", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage"]
            )
            context = browser.new_context()
            page = context.new_page()

            for g in guias:
                resultados[g] = _consultar_en_pagina(page, g)

            context.close()
            browser.close()
    except Exception as e:
        hora_error = _hora_actual_lima()
        for g in guias:
            if g not in resultados:
                resultados[g] = {
                    "Estado": f"Error: {str(e)[:30]}",
                    "Origen": "N/D",
                    "Destino": "N/D",
                    "Vuelos": "N/D",
                    "ETD": "N/D",
                    "ETA": "N/D",
                    "Piezas": "N/D",
                    "Última Consulta": hora_error
                }

    return resultados

def _badge_estado(valor):
    texto_esc = html.escape(str(valor))
    low = str(valor).lower()
    if "entregado" in low:
        estilo = "background:#dcfce7;color:#166534;border:1px solid #86efac;"
    elif "tránsito" in low or "transito" in low:
        estilo = "background:#dbeafe;color:#1e40af;border:1px solid #93c5fd;"
    elif "recibido" in low:
        estilo = "background:#fef9c3;color:#854d0e;border:1px solid #fde047;"
    elif "error" in low or "no encontrado" in low:
        estilo = "background:#fee2e2;color:#991b1b;border:1px solid #fca5a5;"
    else:
        estilo = "background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;"
    return f'<span style="display:inline-block;padding:3px 9px;border-radius:12px;font-size:12px;font-weight:600;{estilo}">{texto_esc}</span>'

# --- FASE 2: PANEL DE MONITOREO Y GESTIÓN ---
st.divider()
st.subheader("2. Panel de Control y Actualización Automática")

auto_refresh = st.checkbox("🔄 Activar actualización automática cada 1 minuto", value=False)

col_btn1, col_btn2 = st.columns([1, 4])
with col_btn1:
    actualizar_ahora = st.button("🔄 Consultar Ahora")

if actualizar_ahora and st.session_state.guias_db:
    with st.spinner("Actualizando datos en tiempo real..."):
        guias_a_consultar = list(st.session_state.guias_db.keys())
        nuevos_datos = consultar_lote_latam(guias_a_consultar)
        for g, datos in nuevos_datos.items():
            st.session_state.guias_db[g] = datos
    st.success("¡Datos actualizados!")
    st.rerun()

if st.session_state.guias_db:
    filas_html = []
    for guia, info in st.session_state.guias_db.items():
        piezas_raw = str(info.get("Piezas", "Pendiente")).strip()
        piezas_txt = piezas_raw if piezas_raw.isdigit() else "—"

        celdas = [
            f"<td><strong>{html.escape(guia)}</strong></td>",
            f"<td>{_badge_estado(info.get('Estado', 'Pendiente'))}</td>",
            f"<td>{html.escape(str(info.get('Origen', 'Pendiente')))}</td>",
            f"<td>{html.escape(str(info.get('Destino', 'Pendiente')))}</td>",
            f"<td>{html.escape(str(info.get('Vuelos', 'Pendiente')))}</td>",
            f"<td>{html.escape(str(info.get('ETD', 'Pendiente')))}</td>",
            f"<td>{html.escape(str(info.get('ETA', 'Pendiente')))}</td>",
            f"<td>{html.escape(piezas_txt)}</td>",
            f"<td>{html.escape(str(info.get('Última Consulta', 'Sin consultar')))}</td>",
        ]
        filas_html.append(f"<tr>{''.join(celdas)}</tr>")

    encabezados = [
        "Guía AWB", "Estado", "Origen", "Destino", "Vuelo",
        "Salida (ETD)", "Llegada (ETA)", "Piezas", "Última Consulta"
    ]
    ths_html = "".join(f"<th>{html.escape(col)}</th>" for col in encabezados)

    tabla_html = f"""
    <div style="width:100%;overflow-x:auto;margin-top:8px;margin-bottom:14px;">
        <table style="margin:0 auto;border-collapse:collapse;font-family:sans-serif;font-size:13px;background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;">
            <thead>
                <tr style="background:#f8fafc;color:#1e293b;border-bottom:2px solid #cbd5e1;">
                    {ths_html}
                </tr>
            </thead>
            <tbody>
                {''.join(filas_html)}
            </tbody>
        </table>
    </div>
    <style>
        table th, table td {{
            text-align: center !important;
            padding: 8px 10px !important;
            border-bottom: 1px solid #e2e8f0 !important;
            white-space: nowrap !important;
            vertical-align: middle !important;
        }}
        tbody tr:nth-child(even) {{
            background-color: #fcfcfd;
        }}
        tbody tr:hover {{
            background-color: #f1f5f9;
        }}
    </style>
    """
    st.markdown(tabla_html, unsafe_allow_html=True)

    # --- SECCIÓN DE ELIMINACIÓN INDIVIDUAL ---
    st.write("### 🗑️ Gestión de Guías Registradas")
    st.write("Selecciona una guía de la lista para retirarla del monitoreo:")

    guias_lista = list(st.session_state.guias_db.keys())
    guia_a_borrar = st.selectbox("Elegir Guía a Eliminar:", options=guias_lista)

    if st.button("❌ Eliminar Guía Seleccionada"):
        if guia_a_borrar in st.session_state.guias_db:
            del st.session_state.guias_db[guia_a_borrar]
            st.success(f"La guía {guia_a_borrar} fue eliminada del panel.")
            st.rerun()
else:
    st.info("Agrega guías arriba para comenzar el monitoreo.")

if auto_refresh and st.session_state.guias_db:
    time.sleep(60)
    guias_a_consultar = list(st.session_state.guias_db.keys())
    nuevos_datos = consultar_lote_latam(guias_a_consultar)
    for g, datos in nuevos_datos.items():
        st.session_state.guias_db[g] = datos
    st.rerun()
