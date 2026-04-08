# Comm100 KB Import

This folder contains a small importer for rebuilding a Comm100 Knowledge Base from an exported article JSON file.

## What the script does

`comm100_kb_importer.py` will:

1. authenticate with Comm100 using OAuth
2. create a new Knowledge Base named `Demo KB` by default
3. create categories in the target KB
4. create articles one by one
5. write a result file with the new KB ID, category ID map, and imported article IDs

## Important limitation from your export

Your `bet99 articles.json` export contains:

- `articles`
- old article IDs
- old `categoryId` values

It does **not** contain category names. Because of that, you need one of these before importing:

- a separate categories JSON file, or
- the source KB ID so the script can read categories from Comm100 first

An example category file is included at `comm100_categories.example.json`.

A ready-to-use inferred hierarchy based on your exported articles is included at `comm100_categories.suggested.json`.

## OAuth flow to use

Comm100 currently documents these OAuth options:

- Authorization Code Grant: recommended
- Refresh Token Grant: for getting a new access token
- Password Grant: deprecated / not recommended

For a production import, use Authorization Code Grant or Refresh Token Grant.

## How to connect the import to the correct site

When you start OAuth authorization, include your Comm100 `siteId` in the authorize request. That is the documented way Comm100 ties the OAuth approval to the correct site.

Example authorization request shape from the docs:

```text
https://dash13.comm100.io/oauth/authorize?client_id=...&response_type=code&redirect_uri=...&code_challenge=...&code_challenge_method=S256&siteId=YOUR_SITE_ID
```

After you receive the authorization code, exchange it for a token, then run the importer with:

- `--auth-code`
- `--code-verifier`
- `--client-id`
- `--redirect-uri`

If you already have a refresh token, you can skip the browser step and use:

- `--refresh-token`
- `--client-id`
- `--client-secret`

If you already have a valid bearer token, you can use:

- `--access-token`

## Example commands

### 1. Validate the export and category mapping without calling Comm100

```bash
python3 comm100_kb_importer.py \
  --articles-file "/Users/kurtiswallis/Downloads/bet99 articles.json" \
  --categories-file "./comm100_categories.example.json" \
  --dash-domain dash13.comm100.io \
  --api-domain api13.comm100.io \
  --target-kb-name "Demo KB" \
  --dry-run
```

### 2. Import using an existing access token

```bash
python3 comm100_kb_importer.py \
  --articles-file "/Users/kurtiswallis/Downloads/bet99 articles.json" \
  --categories-file "./my_categories.json" \
  --dash-domain dash13.comm100.io \
  --api-domain api13.comm100.io \
  --site-id 80000344 \
  --access-token "$COMM100_ACCESS_TOKEN" \
  --target-kb-name "Demo KB"
```

### 3. Import using a refresh token

```bash
python3 comm100_kb_importer.py \
  --articles-file "/Users/kurtiswallis/Downloads/bet99 articles.json" \
  --categories-file "./my_categories.json" \
  --dash-domain dash13.comm100.io \
  --api-domain api13.comm100.io \
  --site-id 80000344 \
  --client-id "$COMM100_CLIENT_ID" \
  --client-secret "$COMM100_CLIENT_SECRET" \
  --refresh-token "$COMM100_REFRESH_TOKEN" \
  --target-kb-name "Demo KB"
```

### 4. Import by reading categories from the source KB first

```bash
python3 comm100_kb_importer.py \
  --articles-file "/Users/kurtiswallis/Downloads/bet99 articles.json" \
  --source-kb-id "YOUR_SOURCE_KB_GUID" \
  --dash-domain dash13.comm100.io \
  --api-domain api13.comm100.io \
  --site-id 80000344 \
  --access-token "$COMM100_ACCESS_TOKEN" \
  --target-kb-name "Demo KB"
```

## Expected output

The script writes `comm100_import_result.json` with:

- the new KB details
- old category ID -> new category ID mapping
- imported article IDs

## A couple of implementation notes

- The importer can send article bodies as plain text by default.
- If Comm100 WAF blocks a body, rerun with `--encode-body-base64`.
- The script will fail if a KB named `Demo KB` already exists unless you pass `--reuse-existing-kb`.
- If your articles use tags, those tags must already exist in the target site or article creation may fail.
