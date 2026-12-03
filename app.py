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

def get_sp_params(proc_name):
    sql = """
        SELECT PARAMETER_NAME, DATA_TYPE, ORDINAL_POSITION
        FROM INFORMATION_SCHEMA.PARAMETERS
        WHERE SPECIFIC_SCHEMA = DATABASE()
          AND SPECIFIC_NAME = %s
          AND PARAMETER_MODE = 'IN'
        ORDER BY ORDINAL_POSITION
    """
    return query_all(sql, (proc_name,))

def call_sp_smart(proc_name, payload):
    params_meta = get_sp_params(proc_name)
    if not params_meta:
        args = list(payload.values())
    else:
        args = []
        for p in params_meta:
            pname = (p["PARAMETER_NAME"] or "").lower().lstrip("p_")
            dtype = (p["DATA_TYPE"] or "").lower()
            val = None
            for k, v in payload.items():
                kl = k.lower()
                if kl == pname or pname in kl or kl in pname:
                    val = v
                    break
            if val is None:
                idx = p["ORDINAL_POSITION"] - 1
                vals = list(payload.values())
                val = vals[idx] if idx < len(vals) else None
            if val is not None and dtype in ("int", "bigint", "smallint", "tinyint"):
                val = int(float(val))
            elif val is not None and dtype in ("decimal", "float", "double"):
                val = float(val)
            args.append(val)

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
    data = {"lotes": [], "productos": [], "inspectores": [], "tickets": [], "tarifas": [], "formas_pago": []}
    queries = {
        "lotes": "SELECT * FROM lote_agricola ORDER BY id_lote DESC LIMIT 50",
        "productos": "SELECT * FROM producto_fitosanitario ORDER BY id_producto ASC LIMIT 50",
        "inspectores": "SELECT * FROM inspector ORDER BY id_inspector ASC LIMIT 50",
        "tickets": "SELECT * FROM ticket_acopio ORDER BY fecha_recepcion DESC LIMIT 50",
        "tarifas": "SELECT * FROM tarifa_acopio ORDER BY id_tarifa ASC LIMIT 50",
        "formas_pago": "SELECT * FROM forma_pago ORDER BY 1 ASC LIMIT 20"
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
        "lotes": "SELECT * FROM lote_agricola ORDER BY id_lote DESC LIMIT 50",
        "tickets": "SELECT * FROM ticket_acopio ORDER BY fecha_recepcion DESC LIMIT 50"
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
        call_sp_smart("sp_registrar_aplicacion_fito", {
            "id_lote": d["id_lote"],
            "id_producto": d["id_producto"],
            "id_inspector": d.get("id_inspector", 1),
            "fecha_aplicacion": d["fecha_aplicacion"],
            "dosis": d["dosis"],
            "unidad": d["unidad"],
            "responsable": d["responsable"]
        })
        return jsonify({"ok": True, "mensaje": "Aplicación fitosanitaria registrada. Periodo de carencia actualizado automáticamente."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Regla Sanitaria MySQL ({err.errno}): {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

@app.route("/api/habilitar-lote", methods=["POST"])
def habilitar_lote():
    d = request.json
    try:
        call_sp_smart("sp_habilitar_lote", {
            "id_lote": d["id_lote"],
            "nuevo_estado": d["nuevo_estado"],
            "motivo": d["motivo"],
            "usuario": d["usuario"]
        })
        return jsonify({"ok": True, "mensaje": f"Estado del lote actualizado a {d['nuevo_estado']} y auditado en bitácora."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Validación Lote / Trigger ({err.errno}): {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

@app.route("/api/ticket", methods=["POST"])
def crear_ticket():
    d = request.json
    conn = get_db()
    try:
        cols_info = query_all("""
            SELECT COLUMN_NAME, EXTRA FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ticket_acopio'
        """)
        col_names = {c["COLUMN_NAME"].lower() for c in cols_info if "auto_increment" not in (c["EXTRA"] or "").lower()}

        nro = d["nro_ticket"].strip()
        bruto = float(d["peso_bruto"])
        tara = float(d["peso_tara"])
        descarte = float(d.get("porcentaje_descarte", 2.0))
        neto = round((bruto - tara) * (1 - descarte / 100.0), 2)

        valores_posibles = {
            "nro_ticket": nro,
            "codigo_ticket": nro,
            "id_lote": int(d["id_lote"]),
            "id_inspector": int(d["id_inspector"]),
            "peso_bruto_kg": bruto,
            "tara_kg": tara,
            "peso_tara_kg": tara,
            "porcentaje_descarte": descarte,
            "peso_neto_kg": neto,
            "humedad_pct": float(d["humedad"]),
            "calibre_mm": float(d["calibre"]),
            "estado_ticket": "PENDIENTE"
        }

        insert_cols = [c for c in valores_posibles if c in col_names]
        insert_vals = [valores_posibles[c] for c in insert_cols]

        if "fecha_recepcion" in col_names:
            insert_cols.append("fecha_recepcion")
            placeholders = ", ".join(["%s"] * len(insert_vals) + ["NOW()"])
        else:
            placeholders = ", ".join(["%s"] * len(insert_vals))

        sql = f"INSERT INTO ticket_acopio ({', '.join(insert_cols)}) VALUES ({placeholders})"
        cur = conn.cursor()
        cur.execute(sql, insert_vals)
        conn.commit()
        cur.close()
        return jsonify({
            "ok": True,
            "nuevo_nro_ticket": nro,
            "mensaje": f"Ticket {nro} registrado en balanza (Peso Neto: {neto} kg)."
        })
    except mysql.connector.Error as err:
        conn.rollback()
        return jsonify({"ok": False, "error": f"Validación Balanza / Trigger ({err.errno}): {err.msg}"}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"ok": False, "error": str(e)}), 400
    finally:
        conn.close()

@app.route("/api/liquidar", methods=["POST"])
def liquidar_ticket():
    d = request.json
    try:
        call_sp_smart("sp_liquidar_ticket", {
            "nro_ticket": d["nro_ticket"],
            "id_ticket": d["nro_ticket"],
            "id_tarifa": d["id_tarifa"],
            "id_forma_pago": d["forma_pago"],
            "forma_pago": d["forma_pago"]
        })
        return jsonify({"ok": True, "mensaje": f"Liquidación emitida para el ticket {d['nro_ticket']} y reflejada en Vistas Analíticas."})
    except mysql.connector.Error as err:
        return jsonify({"ok": False, "error": f"Validación Liquidación ({err.errno}): {err.msg}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)), debug=True)