"""Localhost web server and REST API for the Medallion Pipeline Dashboard.

Runs seamlessly in LOCAL mode (S3-compatible filesystem storage under local_datalake/)
without AWS credentials, and supports AWS mode when STORAGE_MODE=aws and credentials/
DATA_BUCKET are configured.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pipeline_runner import (  # noqa: E402
    ensure_initial_data,
    get_dashboard_snapshot,
    get_system_status,
    preview_object,
    run_pipeline_for_key,
    seed_and_run_sample_data,
    upload_bytes_to_incoming,
)
from storage import (  # noqa: E402
    LocalObjectNotFoundError,
    get_default_bucket,
    get_s3_client,
    get_storage_mode,
)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB upload limit


@app.after_request
def add_security_headers(response: Response) -> Response:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else response.headers.get("Cache-Control", "no-cache")
    return response


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def api_health():
    status = get_system_status()
    return jsonify({"ok": True, **status})


@app.route("/api/dashboard")
def api_dashboard():
    try:
        snapshot = get_dashboard_snapshot()
        return jsonify(snapshot)
    except Exception as exc:
        return jsonify({"error": str(exc), "error_type": type(exc).__name__}), 500


@app.route("/api/upload", methods=["POST"])
def api_upload():
    if "file" not in request.files:
        return jsonify({"error": "No file part in request. Please select a CSV or JSON file."}), 400
    file_obj = request.files["file"]
    filename = (file_obj.filename or "").strip()
    if not filename:
        return jsonify({"error": "Empty filename provided."}), 400
    lower = filename.lower()
    if not (lower.endswith(".csv") or lower.endswith(".json")):
        return jsonify({"error": "Unsupported file type. Please upload a .csv or .json file."}), 400

    payload = file_obj.read()
    if not payload:
        return jsonify({"error": "Uploaded file is empty."}), 400

    try:
        uploaded = upload_bytes_to_incoming(
            filename=filename,
            payload=payload,
            content_type=file_obj.content_type,
        )
        result = run_pipeline_for_key(uploaded["key"], bucket=uploaded["bucket"])
        http_code = 200 if result.get("status") == "SUCCESS" else 422
        return jsonify({"upload": uploaded, "pipeline": result}), http_code
    except Exception as exc:
        return jsonify({"error": str(exc), "error_type": type(exc).__name__}), 500


@app.route("/api/run-sample", methods=["POST"])
def api_run_sample():
    try:
        results = seed_and_run_sample_data()
        all_ok = all(r.get("status") == "SUCCESS" for r in results)
        return jsonify({"ok": all_ok, "results": results}), (200 if all_ok else 422)
    except Exception as exc:
        return jsonify({"error": str(exc), "error_type": type(exc).__name__}), 500


@app.route("/api/object/preview")
def api_object_preview():
    key = (request.args.get("key") or "").strip()
    limit = min(max(int(request.args.get("limit", 100)), 1), 1000)
    if not key:
        return jsonify({"error": "Missing 'key' query parameter."}), 400
    try:
        return jsonify(preview_object(key, limit=limit))
    except LocalObjectNotFoundError:
        return jsonify({"error": f"Object not found: {key}"}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc), "error_type": type(exc).__name__}), 500


@app.route("/api/object/download")
def api_object_download():
    key = (request.args.get("key") or "").strip()
    inline = request.args.get("inline", "0") == "1"
    if not key:
        return jsonify({"error": "Missing 'key' query parameter."}), 400
    try:
        mode = get_storage_mode()
        bucket = get_default_bucket(mode)
        client = get_s3_client(mode)
        obj = client.get_object(Bucket=bucket, Key=key)
        body = obj["Body"].read()
        content_type = obj.get("ContentType", "application/octet-stream")
        filename = key.rsplit("/", 1)[-1]
        disposition = "inline" if inline else f'attachment; filename="{filename}"'
        return Response(
            body,
            mimetype=content_type,
            headers={"Content-Disposition": disposition},
        )
    except LocalObjectNotFoundError:
        return jsonify({"error": f"Object not found: {key}"}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc), "error_type": type(exc).__name__}), 500


if __name__ == "__main__":
    mode = get_storage_mode()
    if mode == "local":
        ensure_initial_data()
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    print(f"Starting Medallion Pipeline Dashboard on http://{host}:{port} (STORAGE_MODE={mode})")
    app.run(host=host, port=port, debug=False)
