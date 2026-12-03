import os
from flask import Flask, render_template, request, jsonify
import mysql.connector
from mysql.connector import Error
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

def get_db_connection():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME"),
        ssl_disabled=False
    )

def fetch_all(query, params=None):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(query, params or ())
        rows = cursor.fetchall()
        for row in rows:
            for k, v in row.items():
                if v is not None and not isinstance(v, (int, float, str, bool)):
                    row[k] = str(v)
        return rows
    finally:
        cursor.close()
        conn.close()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/health")
def health():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT DATABASE() AS db, VERSION() AS version")
        info = cursor.fetchone()
        cursor.close()
        conn.close()
        return jsonify({"ok": True, "db": info["db"], "version": info["version"]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# --- CONSULTAS A VISTAS Y AUDITORÍA ---
@app.route("/api/vistas/<nombre_vista>")
def consultar_vista(nombre_vista):
    permitidas = {
        "territorial": "v_resumen_territorial",
        "certificaciones": "v_estado_certificaciones",
        "liquidaciones": "v_liquidaciones_productor",
        "trazabilidad": "v_trazabilidad_pallet",
        "auditoria": "auditoria_estado_lote"
    }
    tabla = permitidas.get(nombre_vista)
    if not tabla:
        return jsonify({"error": "Vista no permitida"}), 400
    try:
        orden = "ORDER BY 1 DESC LIMIT 25" if nombre_vista == "auditoria" else ""
        data = fetch_all(f"SELECT * FROM {tabla} {orden}")
        return jsonify({"ok": True, "data": data})
    except Error as err:
        return jsonify({"ok": False, "error": err.msg}), 400

# --- PROCEDIMIENTO 1: APLICACIÓN FITOSANITARIA ---
@app.route("/api/fito", methods=["POST"])
def registrar_fito():
    d = request.json
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.callproc("sp_registrar_aplicacion_fito", [
            int(d["id_lote"]),
            int(d["id_producto"]),
            d["fecha_aplicacion"],
            float(d["dosis"]),
            d["unidad"],
            d["responsable"]
        ])
        conn.commit()
        return jsonify({"ok": True, "mensaje": "Aplicación fitosanitaria registrada. Lote pasado a estado RESTRINGIDO_CARENCIA."})
    except Error as err:
        return jsonify({"ok": False, "error": err.msg}), 400
    finally:
        cursor.close()
        conn.close()

# --- PROCEDIMIENTO 2: HABILITAR / CAMBIAR ESTADO DE LOTE ---
@app.route("/api/habilitar-lote", methods=["POST"])
def habilitar_lote():
    d = request.json
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.callproc("sp_habilitar_lote", [
            int(d["id_lote"]),
            d["nuevo_estado"],
            d["motivo"],
            d["usuario"]
        ])
        conn.commit()
        return jsonify({"ok": True, "mensaje": f"Estado actualizado a {d['nuevo_estado']} y registrado en auditoría."})
    except Error as err:
        return jsonify({"ok": False, "error": err.msg}), 400
    finally:
        cursor.close()
        conn.close()

# --- TRIGGER DE INTEGRIDAD: INGRESO DE TICKET DE ACOPIO ---
@app.route("/api/ticket", methods=["POST"])
def registrar_ticket():
    d = request.json
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        sql = """
            INSERT INTO ticket_acopio
            (id_lote, id_inspector, codigo_ticket, fecha_recepcion, peso_bruto_kg, peso_tara_kg, humedad_pct, calibre_mm)
            VALUES (%s, %s, %s, NOW(), %s, %s, %s, %s)
        """
        cursor.execute(sql, (
            int(d["id_lote"]),
            int(d["id_inspector"]),
            d["codigo_ticket"],
            float(d["peso_bruto"]),
            float(d["peso_tara"]),
            float(d["humedad"]),
            float(d["calibre"])
        ))
        conn.commit()
        return jsonify({"ok": True, "mensaje": f"Ticket {d['codigo_ticket']} registrado correctamente en balanza."})
    except Error as err:
        return jsonify({"ok": False, "error": f"Bloqueado por Trigger SQL: {err.msg}"}), 400
    finally:
        cursor.close()
        conn.close()

# --- PROCEDIMIENTO 3: LIQUIDACIÓN DE TICKET ---
@app.route("/api/liquidar", methods=["POST"])
def liquidar_ticket():
    d = request.json
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.callproc("sp_liquidar_ticket", [
            int(d["id_ticket"]),
            int(d["id_tarifa"]),
            d["forma_pago"]
        ])
        conn.commit()
        return jsonify({"ok": True, "mensaje": "Liquidación generada y asociada al productor."})
    except Error as err:
        return jsonify({"ok": False, "error": err.msg}), 400
    finally:
        cursor.close()
        conn.close()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=True)