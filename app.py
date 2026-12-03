import os
from flask import Flask, render_template, request, jsonify
import mysql.connector
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

def get_db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME", "mpf_trazabilidad_db"),
        ssl_disabled=False
    )

def query_all(sql, params=None):
    conn = get_db()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params or ())
        rows = cur.fetchall()
        cur.close()
        return rows
    finally:
        conn.close()

def call_sp(proc_name, args):
    conn = get_db()
    try:
        cur = conn.cursor(dictionary=True)
        cur.callproc(proc_name, args)
        for res in cur.stored_results():
            res.fetchall()
        conn.commit()
        cur.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/health")
def health():
    try:
        rows = query_all("SELECT DATABASE() AS db, VERSION() AS version")
        return jsonify({"ok": True, **rows[0]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/catalogos")
def catalogos():
    data = {"lotes": [], "productos": [], "inspectores": [], "tickets": [], "tarifas": []}
    queries = {
        "lotes": "SELECT * FROM lote_agricola ORDER BY 1 DESC LIMIT 50",
        "productos": "SELECT * FROM producto_fitosanitario ORDER BY 1 ASC LIMIT 50",
        "inspectores": "SELECT * FROM inspector ORDER BY 1 ASC LIMIT 50",
        "tickets": "SELECT * FROM ticket_acopio ORDER BY 1 DESC LIMIT 50",
        "tarifas": "SELECT * FROM tarifa_acopio ORDER BY 1 ASC LIMIT 50",
    }
    for key, sql in queries.items():
        try:
            data[key] = query_all(sql)
        except Exception:
            data[key] = []
    return jsonify({"ok": True, "data": data})

@app.route("/api/vistas/<nombre>")
def vistas(nombre):
    mapa = {
        "territorial": "SELECT * FROM v_resumen_territorial",
        "certificaciones": "SELECT * FROM v_estado_certificaciones",
        "liquidaciones": "SELECT * FROM v_liquidaciones_productor",
        "trazabilidad": "SELECT * FROM v_trazabilidad_pallet",
        "auditoria": "SELECT * FROM auditoria_estado_lote ORDER BY 1 DESC LIMIT 30",
        "productores": "SELECT * FROM productor LIMIT 50",
        "parcelas": "SELECT * FROM parcela LIMIT 50",
        "lotes": "SELECT * FROM lote_agricola LIMIT 50"
    }
    if nombre not in mapa:
        return jsonify({"ok": False, "error": "Vista no permitida"}), 400
    try:
        rows = query_all(mapa[nombre])
        return jsonify({"ok": True, "data": rows})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/fito", methods=["POST"])
def registrar_fito():
    d = request.json
    try:
        call_sp("sp_registrar_aplicacion_fito", [
            int(d["id_lote"]),
            int(d["id_producto"]),
            d["fecha_aplicacion"],
            float(d["dosis"]),
            d["unidad"],
            d["responsable"]
        ])
        return jsonify({"ok": True, "mensaje": "Aplicación fitosanitaria registrada. Periodo de carencia actualizado automáticamente."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Validación MySQL: {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

@app.route("/api/habilitar-lote", methods=["POST"])
def habilitar_lote():
    d = request.json
    try:
        call_sp("sp_habilitar_lote", [
            int(d["id_lote"]),
            d["nuevo_estado"],
            d["motivo"],
            d["usuario"]
        ])
        return jsonify({"ok": True, "mensaje": f"Estado del lote actualizado a {d['nuevo_estado']} y registrado en auditoría."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Regla de Negocio / Trigger: {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

@app.route("/api/ticket", methods=["POST"])
def crear_ticket():
    d = request.json
    conn = get_db()
    try:
        cur = conn.cursor()
        sql = """
            INSERT INTO ticket_acopio
            (id_lote, id_inspector, codigo_ticket, fecha_recepcion, peso_bruto_kg, peso_tara_kg, humedad_pct, calibre_mm)
            VALUES (%s, %s, %s, NOW(), %s, %s, %s, %s)
        """
        cur.execute(sql, (
            int(d["id_lote"]),
            int(d["id_inspector"]),
            d["codigo_ticket"].strip(),
            float(d["peso_bruto"]),
            float(d["peso_tara"]),
            float(d["humedad"]),
            float(d["calibre"])
        ))
        conn.commit()
        cur.close()
        return jsonify({"ok": True, "mensaje": f"Ticket {d['codigo_ticket']} registrado en balanza correctamente."})
    except mysql.connector.Error as err:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Validación de Balanza / Trigger: {err.msg}"}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"ok": False, "error": str(e)}), 400
    finally:
        conn.close()

@app.route("/api/liquidar", methods=["POST"])
def liquidar_ticket():
    d = request.json
    try:
        call_sp("sp_liquidar_ticket", [
            int(d["id_ticket"]),
            int(d["id_tarifa"]),
            d["forma_pago"]
        ])
        return jsonify({"ok": True, "mensaje": "Liquidación emitida y calculada oficialmente."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Validación Liquidación: {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)), debug=True)