"""
GoDaddy Product Upload Tool
----------------------------
Local Flask app that scans Gmail for product label images,
uses Claude Vision to extract product data, and exports a
GoDaddy-ready CSV (draft, no prices).

Setup:
  pip install flask anthropic google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client Pillow

Run:
  python app.py
  Open http://localhost:5000
"""

import os
import io
import json
import base64
import csv
import re
import datetime
import shutil
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_file, session
from anthropic import Anthropic
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

app = Flask(__name__)
app.secret_key = os.urandom(24)
os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

ANTHROPIC_CLIENT = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))

# ── OAuth config ───────────────────────────────────────────────────────────────
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CLIENT_SECRETS_FILE = "credentials.json"
REDIRECT_URI = "http://localhost:5000/oauth2callback"

# ── In-memory session store ────────────────────────────────────────────────────
_store: dict = {}


def get_store():
    sid = session.get("sid")
    if not sid:
        import uuid
        sid = str(uuid.uuid4())
        session["sid"] = sid
    return _store.setdefault(sid, {"emails": [], "images": [], "products": []})


# ── Pages ──────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Gmail OAuth ────────────────────────────────────────────────────────────────

@app.route("/auth/start")
def auth_start():
    if not Path(CLIENT_SECRETS_FILE).exists():
        return jsonify({"error": "credentials.json not found. See SETUP.md."}), 400
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE, scopes=SCOPES, redirect_uri=REDIRECT_URI
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        code_challenge_method="S256",
    )
    session["oauth_state"] = state
    session["code_verifier"] = flow.code_verifier
    return jsonify({"auth_url": auth_url})


@app.route("/oauth2callback")
def oauth2callback():
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        state=session.get("oauth_state"),
    )
    flow.code_verifier = session.get("code_verifier")
    flow.fetch_token(authorization_response=request.url)
    creds = flow.credentials
    store = get_store()
    store["creds"] = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": list(creds.scopes),
    }
    return "<script>window.location='/';</script>"


@app.route("/auth/status")
def auth_status():
    store = get_store()
    return jsonify({"connected": "creds" in store})


# ── Scan Gmail ─────────────────────────────────────────────────────────────────

@app.route("/gmail/scan", methods=["POST"])
def gmail_scan():
    store = get_store()
    if "creds" not in store:
        return jsonify({"error": "Not authenticated"}), 401

    data = request.json
    date_from = data.get("date_from", "")
    date_to = data.get("date_to", "")
    sender = data.get("sender", "").strip()
    subject_kw = data.get("subject_kw", "").strip()

    creds = Credentials(
        **{k: v for k, v in store["creds"].items() if k != "scopes"},
        scopes=store["creds"]["scopes"],
    )
    service = build("gmail", "v1", credentials=creds)

    # Build Gmail query — in:inbox only, end date +1 day to make it inclusive
    query_parts = ["in:inbox"]
    if date_from:
        d = datetime.datetime.strptime(date_from, "%Y-%m-%d")
        query_parts.append(f"after:{d.strftime('%Y/%m/%d')}")
    if date_to:
        d = datetime.datetime.strptime(date_to, "%Y-%m-%d")
        d = d + datetime.timedelta(days=1)
        query_parts.append(f"before:{d.strftime('%Y/%m/%d')}")
    if sender:
        query_parts.append(f"from:{sender}")
    if subject_kw:
        query_parts.append(f"subject:{subject_kw}")

    query = " ".join(query_parts)
    results = service.users().messages().list(userId="me", q=query, maxResults=100).execute()
    messages = results.get("messages", [])
    print(f"\nQuery: {query}")
    print(f"Messages found: {len(messages)}")

    emails = []
    all_images = []

    for msg_ref in messages:
        msg = service.users().messages().get(
            userId="me", id=msg_ref["id"], format="full"
        ).execute()
        headers = {h["name"]: h["value"] for h in msg["payload"].get("headers", [])}
        subject = headers.get("Subject", "(no subject)")
        sender_addr = headers.get("From", "")
        date_str = headers.get("Date", "")

        parts = _get_parts(msg["payload"])

        # Keep only images larger than 50KB — filters out logos and tracking pixels
        image_parts = [
            p for p in parts
            if p.get("mimeType", "").startswith("image/")
            and p.get("body", {}).get("size", 0) > 50000
        ]

        print(f"  [{subject[:50]}] images kept: {len(image_parts)}")

        if not image_parts:
            continue

        emails.append({
            "id": msg_ref["id"],
            "subject": subject,
            "sender": sender_addr,
            "date": date_str[:16],
            "image_count": len(image_parts),
        })

        for part in image_parts:
            if part.get("body", {}).get("attachmentId"):
                att = service.users().messages().attachments().get(
                    userId="me",
                    messageId=msg_ref["id"],
                    id=part["body"]["attachmentId"],
                ).execute()
                img_data = base64.urlsafe_b64decode(att["data"])
            elif part.get("body", {}).get("data"):
                img_data = base64.urlsafe_b64decode(part["body"]["data"])
            else:
                continue

            mime = part.get("mimeType", "image/jpeg")
            b64 = base64.b64encode(img_data).decode()
            all_images.append({
                "email_id": msg_ref["id"],
                "email_subject": subject,
                "sender": sender_addr,
                "filename": part.get("filename") or "image.jpg",
                "mime": mime,
                "b64": b64,
                "size_kb": round(len(img_data) / 1024),
                "selected": False,
            })

    store["emails"] = emails
    store["images"] = all_images

    return jsonify({
        "emails": emails,
        "images": [
            {k: v for k, v in img.items() if k != "b64"}
            for img in all_images
        ],
    })


def _get_parts(payload):
    """Recursively collect all MIME parts from a Gmail message payload."""
    parts = []
    if "parts" in payload:
        for p in payload["parts"]:
            parts.extend(_get_parts(p))
    else:
        parts.append(payload)
    return parts


# ── Image thumbnails & selection ───────────────────────────────────────────────

@app.route("/images/thumbnail/<int:idx>")
def thumbnail(idx):
    store = get_store()
    images = store.get("images", [])
    if idx >= len(images):
        return "", 404
    img = images[idx]
    data = base64.b64decode(img["b64"])
    return send_file(io.BytesIO(data), mimetype=img["mime"])


@app.route("/images/select", methods=["POST"])
def select_images():
    store = get_store()
    indices = set(request.json.get("indices", []))
    for i, img in enumerate(store.get("images", [])):
        img["selected"] = i in indices
    return jsonify({"ok": True})


# ── AI Extraction ──────────────────────────────────────────────────────────────

@app.route("/extract/start", methods=["POST"])
def extract_start():
    """Extract product data from a single image by index."""
    store = get_store()
    images = store.get("images", [])
    data = request.json or {}
    idx = data.get("index")

    if idx is None or idx >= len(images):
        return jsonify({"error": "Invalid image index"}), 400

    img = images[idx]
    result = _extract_product(img)
    result["image_idx"] = idx
    result["filename"] = img["filename"]
    return jsonify({"product": result})


def _extract_product(img: dict) -> dict:
    """Call Claude Vision to read a product label and return structured data."""
    prompt = """You are reading a product label or tag photo to extract listing data for an e-commerce store.

Extract the following fields exactly as shown on the label. If a field is not visible, return an empty string.

Return ONLY valid JSON with no markdown, no code fences, no explanation:
{
  "title": "product name/title from the label",
  "sku": "SKU or item number or model number from the label",
  "barcode": "barcode or UPC number digits only no spaces",
  "measurements": "dimensions e.g. 3x4x2 inches or weight",
  "pcs_per_case": "number of pieces per case or box or pack",
  "description": "1-2 sentence product description based on what you can read"
}"""

    response = ANTHROPIC_CLIENT.messages.create(
        model="claude-opus-4-5",
        max_tokens=500,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img["mime"],
                        "data": img["b64"],
                    },
                },
                {"type": "text", "text": prompt},
            ],
        }],
    )

    raw = response.content[0].text.strip()
    raw = re.sub(r"^```[a-z]*\n?", "", raw)
    raw = re.sub(r"\n?```$", "", raw)

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {
            "title": "",
            "sku": "",
            "barcode": "",
            "measurements": "",
            "pcs_per_case": "",
            "description": raw[:200],
        }


# ── CSV Export ─────────────────────────────────────────────────────────────────

@app.route("/export/csv", methods=["POST"])
def export_csv():
    """Generate a GoDaddy-compatible product CSV — all items hidden, price 99."""
    store = get_store()
    all_images = store.get("images", [])
    data = request.json
    products = data.get("products", [])
    image_indices = data.get("image_indices", [])  # ordered list matching products

    # Remove duplicate barcodes — keep first occurrence only
    seen_barcodes = set()
    deduped = []
    deduped_indices = []
    for idx, p in enumerate(products):
        barcode = p.get("barcode", "").strip()
        if barcode and barcode in seen_barcodes:
            print(f"  Duplicate barcode removed: {barcode} ({p.get('title', '')})")
            continue
        if barcode:
            seen_barcodes.add(barcode)
        deduped.append(p)
        deduped_indices.append(image_indices[idx] if idx < len(image_indices) else None)
    products = deduped
    image_indices = deduped_indices

    # Save product images to a local folder next to the CSV so you can upload them to GoDaddy
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    images_folder = Path(f"exported_images_{timestamp}")
    images_folder.mkdir(exist_ok=True)
    saved_image_paths = []
    for i, img_idx in enumerate(image_indices):
        if img_idx is not None and img_idx < len(all_images):
            img = all_images[img_idx]
            ext = img["mime"].split("/")[-1] if "/" in img["mime"] else "jpg"
            name_safe = re.sub(r"[^a-zA-Z0-9_-]", "_", products[i].get("title", f"product_{i}"))[:40]
            filename = f"{str(i+1).zfill(3)}_{name_safe}.{ext}"
            img_path = images_folder / filename
            with open(img_path, "wb") as f:
                f.write(base64.b64decode(img["b64"]))
            saved_image_paths.append(str(img_path))
            print(f"  Saved image: {img_path}")
        else:
            saved_image_paths.append("")

    fieldnames = [
        "SKU",
        "Name",
        "Price",
        "Sale Price",
        "Description",
        "Track Inventory",
        "QTY",
        "Backorder",
        "Weight",
        "Hidden",
        "Category",
        "Image URL",
    ]

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()

    for i, p in enumerate(products):
        title = p.get("title", "").strip()
        barcode = p.get("barcode", "").strip()
        pcs = p.get("pcs_per_case", "").strip()
        extracted_sku = p.get("sku", "").strip()

        # Barcode fills the SKU field — store convention
        sku = re.sub(r"[^a-zA-Z0-9-]", "", barcode) if barcode else f"SKU-{str(i+1).zfill(4)}"

        # Build name in format: S162770 - Squeeze Bead Ice Cream (144pcs/cs)
        # Uses the extracted SKU from the label, not the barcode
        name_parts = []
        if extracted_sku:
            name_parts.append(extracted_sku)
        if title:
            name_parts.append(title)
        name = " - ".join(name_parts) if name_parts else "Unnamed Product"
        if pcs:
            name += f" ({pcs}pcs/cs)"

        # Build description — barcode and measurements for reference
        desc_parts = [p.get("description", "").strip()]
        if barcode:
            desc_parts.append(f"UPC: {barcode}")
        if p.get("measurements", "").strip():
            desc_parts.append(f"Measurements: {p.get('measurements', '').strip()}")
        description = " | ".join([d for d in desc_parts if d])

        writer.writerow({
            "SKU": sku,
            "Name": name,
            "Price": "99",             # placeholder — update in GoDaddy before publishing
            "Sale Price": "",
            "Description": description,
            "Track Inventory": "TRUE",
            "QTY": "0",
            "Backorder": "FALSE",
            "Weight": "",
            "Hidden": "TRUE",          # hidden from customers until you publish manually
            "Category": "",
            "Image URL": "",           # images saved locally — upload manually in GoDaddy
        })

    output.seek(0)
    filename = f"godaddy_products_{timestamp}.csv"
    print(f"\n  Images saved to folder: {images_folder.resolve()}")
    print(f"  Upload these images manually in GoDaddy after CSV import.\n")
    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=filename,
    )


if __name__ == "__main__":
    print("\n===========================================")
    print("  GoDaddy Product Upload Tool")
    print("  http://localhost:5000")
    print("===========================================\n")
    app.run(debug=True, port=5000)