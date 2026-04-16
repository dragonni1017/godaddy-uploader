# GoDaddy Product Upload Tool

A local Python app that scans your Gmail for product label images,
uses Claude Vision AI to extract product data, and exports a
GoDaddy-ready CSV (all items set to Draft, no prices).

---

## What it does

1. Connects to your Gmail (read-only — cannot send, delete, or modify anything)
2. Scans emails by date range / sender / subject keyword
3. Shows all image attachments as thumbnails — you pick which ones are product labels
4. Sends selected images to Claude Vision AI, which reads the label and extracts:
   - Product title / name
   - Barcode / UPC
   - Measurements / dimensions
   - Pieces per case
   - Short description
5. You review and correct the extracted data in a table
6. Downloads a GoDaddy-compatible CSV with all products set to **Draft** and **no prices**
7. You import the CSV to GoDaddy, then set prices yourself

---

## Setup (one-time)

### 1. Install Python dependencies

```bash
pip install flask anthropic google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client Pillow
```

### 2. Get your Anthropic API key

- Go to https://console.anthropic.com
- Create an API key
- Set it as an environment variable:

**Mac / Linux:**
```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

**Windows (Command Prompt):**
```
set ANTHROPIC_API_KEY=sk-ant-...
```

**Windows (PowerShell):**
```
$env:ANTHROPIC_API_KEY="sk-ant-..."
```

### 3. Set up Gmail API access

1. Go to https://console.cloud.google.com
2. Create a new project (or use an existing one)
3. Enable the **Gmail API**:
   - APIs & Services → Library → search "Gmail API" → Enable
4. Create OAuth credentials:
   - APIs & Services → Credentials → Create Credentials → OAuth client ID
   - Application type: **Web application**
   - Authorized redirect URIs: add `http://localhost:5000/oauth2callback`
   - Click Create
5. Download the JSON file and save it as **`credentials.json`** in this folder

---

## Running the app

```bash
python app.py
```

Then open your browser to: **http://localhost:5000**

---

## Importing the CSV to GoDaddy

1. Log in to your GoDaddy store admin
2. Go to **Products** → **Import**
3. Upload the downloaded CSV file
4. All products will import as **Draft** (not visible to customers)
5. Open each product, set your price, then publish when ready

---

## Notes

- Price columns are intentionally blank — this tool never touches pricing
- The CSV uses GoDaddy / Shopify-compatible column format
- Images stay on your computer and in Gmail — nothing is uploaded anywhere
- API costs: Claude Vision is approximately $0.01–0.03 per image depending on size
- The app runs entirely locally; no data is sent anywhere except to Anthropic's API for image reading

---

## Troubleshooting

**"credentials.json not found"**
→ Download your OAuth credentials from Google Cloud Console and save as `credentials.json` in this folder.

**"ANTHROPIC_API_KEY not set"**
→ Set the environment variable before running `python app.py`.

**Gmail scan returns no results**
→ Try widening your date range or removing sender/subject filters.

**Extraction shows wrong data**
→ Edit fields directly in the review table before exporting. The AI reads what's visible on the label — blurry or partial images may need manual correction.
