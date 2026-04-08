#!/usr/bin/env python3
"""
Import a Comm100 Knowledge Base from an exported article JSON file.

This script:
1. Obtains an OAuth access token (or uses one you already have)
2. Creates a new Knowledge Base
3. Creates categories in the new KB
4. Creates articles one by one

Notes:
- The exported `bet99 articles.json` file only contains article records and old
  `categoryId` values. It does not include category names.
- To rebuild the category tree correctly, provide either:
  * `--categories-file` with category metadata, or
  * `--source-kb-id` so the script can read categories from the source KB.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


ZERO_GUID = "00000000-0000-0000-0000-000000000000"


class Comm100Error(RuntimeError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import Comm100 articles into a new Knowledge Base."
    )
    parser.add_argument(
        "--articles-file",
        default="/Users/kurtiswallis/Downloads/bet99 articles.json",
        help="Path to the exported article JSON file.",
    )
    parser.add_argument(
        "--target-kb-name",
        default="Demo KB",
        help="Name of the new Comm100 Knowledge Base to create.",
    )
    parser.add_argument(
        "--dash-domain",
        default=os.getenv("COMM100_DASH_DOMAIN", ""),
        help="Comm100 dashboard domain, e.g. dash13.comm100.io.",
    )
    parser.add_argument(
        "--api-domain",
        default=os.getenv("COMM100_API_DOMAIN", ""),
        help="Comm100 API domain, e.g. api13.comm100.io.",
    )
    parser.add_argument(
        "--site-id",
        default=os.getenv("COMM100_SITE_ID", ""),
        help="Comm100 site ID used during OAuth authorization.",
    )
    parser.add_argument(
        "--access-token",
        default=os.getenv("COMM100_ACCESS_TOKEN", ""),
        help="Existing OAuth access token.",
    )
    parser.add_argument(
        "--client-id",
        default=os.getenv("COMM100_CLIENT_ID", ""),
        help="OAuth client ID.",
    )
    parser.add_argument(
        "--client-secret",
        default=os.getenv("COMM100_CLIENT_SECRET", ""),
        help="OAuth client secret. Needed for refresh token flow.",
    )
    parser.add_argument(
        "--refresh-token",
        default=os.getenv("COMM100_REFRESH_TOKEN", ""),
        help="OAuth refresh token.",
    )
    parser.add_argument(
        "--auth-code",
        default=os.getenv("COMM100_AUTH_CODE", ""),
        help="OAuth authorization code.",
    )
    parser.add_argument(
        "--code-verifier",
        default=os.getenv("COMM100_CODE_VERIFIER", ""),
        help="PKCE code verifier for auth code flow.",
    )
    parser.add_argument(
        "--redirect-uri",
        default=os.getenv("COMM100_REDIRECT_URI", ""),
        help="OAuth redirect URI used when obtaining the authorization code.",
    )
    parser.add_argument(
        "--categories-file",
        default=os.getenv("COMM100_CATEGORIES_FILE", ""),
        help="Optional JSON file containing source categories.",
    )
    parser.add_argument(
        "--source-kb-id",
        default=os.getenv("COMM100_SOURCE_KB_ID", ""),
        help="If set, read categories from the existing Comm100 KB before importing.",
    )
    parser.add_argument(
        "--output-file",
        default="comm100_import_result.json",
        help="Path for the import result summary JSON.",
    )
    parser.add_argument(
        "--visibility",
        choices=("public", "private"),
        default="public",
        help="Visibility for the new Knowledge Base.",
    )
    parser.add_argument(
        "--status",
        choices=("open", "closed"),
        default="open",
        help="Status for the new Knowledge Base.",
    )
    parser.add_argument(
        "--allow-rating",
        action="store_true",
        help="Enable Helpful / Not Helpful rating on the new KB.",
    )
    parser.add_argument(
        "--remove-powered-by",
        action="store_true",
        help="Set ifRemovePoweredBy=true when creating the KB.",
    )
    parser.add_argument(
        "--encode-body-base64",
        action="store_true",
        help="Send article body as data:text/plain;base64,... for WAF-safe imports.",
    )
    parser.add_argument(
        "--reuse-existing-kb",
        action="store_true",
        help="If a KB with the same name already exists, reuse it instead of failing.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse files and validate mappings without calling Comm100 APIs.",
    )
    return parser.parse_args()


def log(message: str) -> None:
    print(message, flush=True)


def normalize_domains(dash_domain: str, api_domain: str) -> Tuple[str, str]:
    dash_domain = dash_domain.replace("https://", "").strip("/")
    api_domain = api_domain.replace("https://", "").strip("/")

    if not dash_domain and not api_domain:
        raise Comm100Error(
            "Provide --dash-domain or --api-domain, for example dash13.comm100.io."
        )

    if dash_domain and not api_domain:
        if not dash_domain.startswith("dash"):
            raise Comm100Error(f"Unexpected dash domain: {dash_domain}")
        api_domain = "api" + dash_domain[4:]

    if api_domain and not dash_domain:
        if not api_domain.startswith("api"):
            raise Comm100Error(f"Unexpected api domain: {api_domain}")
        dash_domain = "dash" + api_domain[3:]

    return dash_domain, api_domain


def request_json(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Any] = None,
) -> Any:
    encoded_body = None
    effective_headers = dict(headers or {})

    if body is not None:
        if isinstance(body, (dict, list)):
            encoded_body = json.dumps(body).encode("utf-8")
            effective_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            encoded_body = body.encode("utf-8")
        else:
            encoded_body = body

    request = urllib.request.Request(
        url=url,
        method=method,
        headers=effective_headers,
        data=encoded_body,
    )

    try:
        with urllib.request.urlopen(request) as response:
            raw = response.read()
            if not raw:
                return None
            content_type = response.headers.get("Content-Type", "")
            if "application/json" in content_type or raw[:1] in (b"{", b"["):
                return json.loads(raw.decode("utf-8"))
            return raw.decode("utf-8")
    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", errors="replace")
        raise Comm100Error(f"{method} {url} failed: HTTP {exc.code} {payload}") from exc
    except urllib.error.URLError as exc:
        raise Comm100Error(f"{method} {url} failed: {exc}") from exc


def get_access_token(args: argparse.Namespace, dash_domain: str) -> str:
    if args.access_token:
        return args.access_token

    token_url = f"https://{dash_domain}/oauth/token"

    if args.auth_code:
        missing = [
            name
            for name, value in (
                ("client_id", args.client_id),
                ("code_verifier", args.code_verifier),
                ("redirect_uri", args.redirect_uri),
            )
            if not value
        ]
        if missing:
            raise Comm100Error(
                f"Authorization code flow is missing: {', '.join(missing)}"
            )

        form = urllib.parse.urlencode(
            {
                "client_id": args.client_id,
                "code_verifier": args.code_verifier,
                "grant_type": "authorization_code",
                "code": args.auth_code,
                "redirect_uri": args.redirect_uri,
            }
        )
        token = request_json(
            "POST",
            token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=form,
        )
        return token["access_token"]

    if args.refresh_token:
        missing = [
            name
            for name, value in (
                ("client_id", args.client_id),
                ("client_secret", args.client_secret),
            )
            if not value
        ]
        if missing:
            raise Comm100Error(f"Refresh token flow is missing: {', '.join(missing)}")

        form = urllib.parse.urlencode(
            {
                "grant_type": "refresh_token",
                "client_id": args.client_id,
                "client_secret": args.client_secret,
                "refresh_token": args.refresh_token,
            }
        )
        token = request_json(
            "POST",
            token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=form,
        )
        return token["access_token"]

    raise Comm100Error(
        "Provide --access-token, or use --auth-code / --refresh-token with OAuth settings."
    )


def api_url(api_domain: str, path: str, query: Optional[Dict[str, str]] = None) -> str:
    base = f"https://{api_domain}/v4/{path.lstrip('/')}"
    if query:
        return base + "?" + urllib.parse.urlencode(query)
    return base


def auth_headers(access_token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def read_json_file(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_articles(path: str) -> List[Dict[str, Any]]:
    payload = read_json_file(path)
    if isinstance(payload, dict) and isinstance(payload.get("articles"), list):
        return payload["articles"]
    if isinstance(payload, list):
        return payload
    raise Comm100Error("Articles file is not in the expected format.")


def unwrap_collection(payload: Any, preferred_keys: Iterable[str]) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in preferred_keys:
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise Comm100Error("Unable to find a category collection in the response.")


def load_categories_from_file(path: str) -> List[Dict[str, Any]]:
    payload = read_json_file(path)
    return unwrap_collection(payload, ("categories", "items", "data"))


def fetch_source_categories(
    api_domain: str, access_token: str, source_kb_id: str
) -> List[Dict[str, Any]]:
    # The Comm100 KB APIs use /kb/... endpoints. Categories are expected to be
    # exposed at kb/categories and filtered by kbId like other KB resources.
    url = api_url(api_domain, "kb/categories", {"kbId": source_kb_id})
    payload = request_json("GET", url, headers=auth_headers(access_token))
    return unwrap_collection(payload, ("categories", "items", "data"))


def fetch_kb_categories(
    api_domain: str, access_token: str, kb_id: str
) -> List[Dict[str, Any]]:
    url = api_url(api_domain, "kb/categories", {"kbId": kb_id})
    payload = request_json("GET", url, headers=auth_headers(access_token))
    return unwrap_collection(payload, ("categories", "items", "data"))


def fetch_kb_articles(
    api_domain: str, access_token: str, kb_id: str
) -> List[Dict[str, Any]]:
    url = api_url(api_domain, "kb/articles", {"kbId": kb_id, "pageSize": "500"})
    payload = request_json("GET", url, headers=auth_headers(access_token))
    return unwrap_collection(payload, ("articles", "items", "data"))


def get_existing_kb_by_name(
    api_domain: str, access_token: str, kb_name: str
) -> Optional[Dict[str, Any]]:
    url = api_url(api_domain, "kb/knowledgeBases")
    payload = request_json("GET", url, headers=auth_headers(access_token))
    for kb in unwrap_collection(payload, ("knowledgeBases", "items", "data")):
        if kb.get("name") == kb_name:
            return kb
    return None


def create_kb(
    api_domain: str,
    access_token: str,
    kb_name: str,
    visibility: str,
    status: str,
    allow_rating: bool,
    remove_powered_by: bool,
) -> Dict[str, Any]:
    url = api_url(api_domain, "kb/knowledgeBases")
    payload = {
        "name": kb_name,
        "homePageType": "category",
        "homePageId": ZERO_GUID,
        "visibility": visibility,
        "status": status,
        "ifAllowRateHelpfulOrNotHelpful": allow_rating,
        "ifRemovePoweredBy": remove_powered_by,
    }
    return request_json("POST", url, headers=auth_headers(access_token), body=payload)


def parse_error_details(exc: Comm100Error) -> Tuple[Optional[str], Optional[str]]:
    message = str(exc)
    try:
        payload_start = message.find("{")
        if payload_start == -1:
            return None, None
        payload_text = message[payload_start:]
        payload = json.loads(payload_text)
        if isinstance(payload, dict):
            return payload.get("error"), payload.get("message")
    except Exception:
        return None, None
    return None, None


def make_category_payload(
    source_category: Dict[str, Any],
    target_kb_id: str,
    parent_id: str,
) -> Dict[str, Any]:
    source_id = source_category.get("id")
    payload = {
        "id": source_id,
        "name": source_category["name"],
        "kbId": target_kb_id,
        "parentId": parent_id or ZERO_GUID,
    }
    if "order" in source_category and source_category["order"] is not None:
        payload["order"] = source_category["order"]
    if "createdById" in source_category and source_category["createdById"]:
        payload["createdById"] = source_category["createdById"]
    return payload


def create_single_category(
    api_domain: str,
    access_token: str,
    target_kb_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    base_url = api_url(api_domain, "kb/categories")
    query_url = api_url(api_domain, "kb/categories", {"kbId": target_kb_id})
    with_id = dict(payload)
    without_id = {key: value for key, value in payload.items() if key != "id"}

    root_zero = dict(without_id)
    if root_zero.get("parentId") != ZERO_GUID:
        root_zero["parentId"] = payload["parentId"]

    root_kb_parent = dict(without_id)
    if root_kb_parent.get("parentId") == ZERO_GUID:
        root_kb_parent["parentId"] = target_kb_id

    attempts = [
        (base_url, without_id),
        (query_url, {key: value for key, value in without_id.items() if key != "kbId"}),
        (base_url, root_zero),
        (query_url, {key: value for key, value in root_zero.items() if key != "kbId"}),
        (base_url, root_kb_parent),
        (query_url, {key: value for key, value in root_kb_parent.items() if key != "kbId"}),
        (base_url, with_id),
        (query_url, {key: value for key, value in with_id.items() if key != "kbId"}),
    ]

    last_error: Optional[Comm100Error] = None

    for index, (url, body) in enumerate(attempts, start=1):
        try:
            return request_json(
                "POST",
                url,
                headers=auth_headers(access_token),
                body=body,
            )
        except Comm100Error as exc:
            last_error = exc
            error_code, error_message = parse_error_details(exc)
            retryable = error_code in {"ParameterMissing", "ValidationFailed", "InvalidParameter"}
            if not retryable:
                raise
            log(
                f"Category create attempt {index}/{len(attempts)} failed; trying fallback. "
                f"URL={url} Body={json.dumps(body, ensure_ascii=True)} "
                f"Error={error_code or 'unknown'} Message={error_message or str(exc)}"
            )

    assert last_error is not None
    raise last_error


def create_categories(
    api_domain: str,
    access_token: str,
    target_kb_id: str,
    source_categories: List[Dict[str, Any]],
    dry_run: bool = False,
) -> Dict[str, str]:
    if not source_categories:
        raise Comm100Error("No categories were provided or found.")

    categories_by_old_id = {}
    children_by_parent = defaultdict(list)
    root_ids = []

    for category in source_categories:
        old_id = category.get("id")
        name = category.get("name")
        if not old_id or not name:
            raise Comm100Error(f"Category is missing id/name: {category}")
        categories_by_old_id[old_id] = category

    for category in source_categories:
        old_id = category["id"]
        parent_id = category.get("parentId")
        if parent_id and parent_id != ZERO_GUID and parent_id in categories_by_old_id:
            children_by_parent[parent_id].append(old_id)
        else:
            root_ids.append(old_id)

    queue = deque(root_ids)
    ordered_ids: List[str] = []

    while queue:
        current = queue.popleft()
        ordered_ids.append(current)
        children = sorted(
            children_by_parent.get(current, []),
            key=lambda child_id: (
                categories_by_old_id[child_id].get("order", 0),
                categories_by_old_id[child_id]["name"].lower(),
            ),
        )
        queue.extend(children)

    if len(ordered_ids) != len(source_categories):
        missing = set(categories_by_old_id) - set(ordered_ids)
        raise Comm100Error(
            "Category hierarchy contains unresolved parents or cycles: "
            + ", ".join(sorted(missing))
        )

    old_to_new: Dict[str, str] = {}
    existing_target_categories: List[Dict[str, Any]] = []
    root_parent_id = ZERO_GUID

    if not dry_run:
        existing_target_categories = fetch_kb_categories(api_domain, access_token, target_kb_id)
        slash_root = next(
            (
                category
                for category in existing_target_categories
                if category.get("name") == "/" and category.get("parentId") == ZERO_GUID
            ),
            None,
        )
        if slash_root:
            root_parent_id = slash_root["id"]
            log(f"Using built-in Comm100 root category '/' -> {root_parent_id}")

    existing_by_parent_name: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for category in existing_target_categories:
        parent = category.get("parentId") or ZERO_GUID
        name = (category.get("name") or "").strip().lower()
        if name:
            existing_by_parent_name[(parent, name)] = category

    for old_id in ordered_ids:
        source = categories_by_old_id[old_id]
        old_parent_id = source.get("parentId")
        new_parent_id = ZERO_GUID
        if old_parent_id and old_parent_id != ZERO_GUID:
            new_parent_id = old_to_new[old_parent_id]
        else:
            new_parent_id = root_parent_id

        payload = make_category_payload(source, target_kb_id, new_parent_id)
        lookup_key = (new_parent_id, source["name"].strip().lower())

        if dry_run:
            old_to_new[old_id] = f"DRYRUN-{old_id}"
            continue

        existing_match = existing_by_parent_name.get(lookup_key)
        if existing_match:
            old_to_new[old_id] = existing_match["id"]
            log(f"Reusing category: {source['name']} -> {existing_match['id']}")
            continue

        created = create_single_category(
            api_domain,
            access_token,
            target_kb_id,
            payload,
        )
        old_to_new[old_id] = created["id"]
        existing_by_parent_name[lookup_key] = created
        log(f"Created category: {source['name']} -> {created['id']}")

    return old_to_new


def clean_similar_questions(value: Any) -> Optional[List[str]]:
    if not value:
        return None
    if not isinstance(value, list):
        return None
    cleaned = [item.strip() for item in value if isinstance(item, str) and item.strip()]
    cleaned = [item for item in cleaned if item.lower() != "null"]
    return cleaned or None


def maybe_encode_body(body: str, encode_base64: bool) -> str:
    if not encode_base64:
        return body
    encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
    return f"data:text/plain;base64,{encoded}"


def build_article_payload(
    article: Dict[str, Any],
    category_id_map: Dict[str, str],
    encode_body_base64: bool,
) -> Dict[str, Any]:
    old_category_id = article.get("categoryId")
    if old_category_id not in category_id_map:
        raise Comm100Error(
            f"Article '{article.get('title')}' references unknown category ID {old_category_id}"
        )

    payload: Dict[str, Any] = {
        "title": article["title"],
        "categoryId": category_id_map[old_category_id],
        "status": article.get("status", "draft"),
    }

    body = article.get("body")
    if isinstance(body, str):
        payload["body"] = maybe_encode_body(body, encode_body_base64)

    custom_url = article.get("customUrl")
    if custom_url:
        payload["customUrl"] = custom_url

    if article.get("isFeatured") is not None:
        payload["isFeatured"] = bool(article["isFeatured"])

    if isinstance(article.get("views"), int):
        payload["views"] = article["views"]

    similar_questions = clean_similar_questions(article.get("similarQuestions"))
    if similar_questions:
        payload["similarQuestions"] = similar_questions

    tag_ids = article.get("tagIds")
    if isinstance(tag_ids, list) and tag_ids:
        payload["tagIds"] = tag_ids

    return payload


def make_unique_custom_url(base_custom_url: str, index: int) -> str:
    slug = (base_custom_url or "").strip().lower()
    slug = re.sub(r"[^a-z0-9-]+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    if not slug:
        slug = f"article-{index}"
    return f"{slug}-demo-kb-{index}"


def create_single_article(
    api_domain: str,
    access_token: str,
    payload: Dict[str, Any],
    index: int,
) -> Dict[str, Any]:
    url = api_url(api_domain, "kb/articles")
    current_payload = dict(payload)

    while True:
        try:
            return request_json(
                "POST",
                url,
                headers=auth_headers(access_token),
                body=current_payload,
            )
        except Comm100Error as exc:
            error_code, error_message = parse_error_details(exc)

            if error_code == "CustomUrlDuplicated":
                current_payload = dict(current_payload)
                current_payload["customUrl"] = make_unique_custom_url(
                    current_payload.get("customUrl", ""), index
                )
                log(
                    "Article customUrl already exists; retrying with unique customUrl "
                    f"{current_payload['customUrl']}"
                )
                continue

            if error_code == "429" or "Too many requests" in (error_message or str(exc)):
                wait_seconds = 310
                log(
                    f"Rate limited by Comm100. Waiting {wait_seconds} seconds before retrying article {index}."
                )
                time.sleep(wait_seconds)
                continue

            raise


def create_articles(
    api_domain: str,
    access_token: str,
    articles: List[Dict[str, Any]],
    category_id_map: Dict[str, str],
    target_kb_id: str,
    encode_body_base64: bool,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    results = []
    existing_titles = set()

    if not dry_run:
        for article in fetch_kb_articles(api_domain, access_token, target_kb_id):
            title = article.get("title")
            if isinstance(title, str) and title.strip():
                existing_titles.add(title.strip().lower())

    for index, article in enumerate(articles, start=1):
        payload = build_article_payload(article, category_id_map, encode_body_base64)
        title = article.get("title", f"Article #{index}")
        normalized_title = title.strip().lower()

        if dry_run:
            results.append(
                {
                    "sourceTitle": title,
                    "sourceId": article.get("id"),
                    "targetId": f"DRYRUN-{index}",
                }
            )
            continue

        if normalized_title in existing_titles:
            log(f"[{index}/{len(articles)}] Reusing article by title: {title}")
            continue

        created = create_single_article(
            api_domain,
            access_token,
            payload,
            index,
        )
        results.append(
            {
                "sourceTitle": title,
                "sourceId": article.get("id"),
                "targetId": created["id"],
            }
        )
        existing_titles.add(normalized_title)
        log(f"[{index}/{len(articles)}] Created article: {title}")
        time.sleep(0.05)

    return results


def count_tagged_articles(articles: List[Dict[str, Any]]) -> int:
    return sum(1 for article in articles if article.get("tagIds"))


def write_result_file(path: str, payload: Dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    dash_domain, api_domain = normalize_domains(args.dash_domain, args.api_domain)
    articles = load_articles(args.articles_file)

    log(
        f"Loaded {len(articles)} articles from {args.articles_file}. "
        f"Target KB name: {args.target_kb_name}"
    )

    tagged_count = count_tagged_articles(articles)
    if tagged_count:
        log(
            f"Warning: {tagged_count} article(s) contain tagIds. "
            "This script does not create tags, so those calls may fail unless matching tags already exist."
        )

    if args.categories_file:
        source_categories = load_categories_from_file(args.categories_file)
        log(f"Loaded {len(source_categories)} categories from {args.categories_file}")
    elif args.source_kb_id:
        if args.dry_run:
            raise Comm100Error("--dry-run still requires a categories file. Skip --source-kb-id.")
        access_token = get_access_token(args, dash_domain)
        source_categories = fetch_source_categories(api_domain, access_token, args.source_kb_id)
        log(f"Fetched {len(source_categories)} categories from source KB {args.source_kb_id}")
    else:
        raise Comm100Error(
            "Provide --categories-file or --source-kb-id because the article export does not include category names."
        )

    if args.dry_run:
        category_id_map = create_categories(
            api_domain,
            "DRYRUN",
            "DRYRUN-KB",
            source_categories,
            dry_run=True,
        )
        article_results = create_articles(
            api_domain,
            "DRYRUN",
            articles,
            category_id_map,
            "DRYRUN-KB",
            args.encode_body_base64,
            dry_run=True,
        )
        output = {
            "dryRun": True,
            "targetKbName": args.target_kb_name,
            "categoryCount": len(source_categories),
            "articleCount": len(article_results),
        }
        write_result_file(args.output_file, output)
        log(f"Dry run complete. Summary written to {args.output_file}")
        return 0

    access_token = get_access_token(args, dash_domain)

    existing = get_existing_kb_by_name(api_domain, access_token, args.target_kb_name)
    if existing and not args.reuse_existing_kb:
        raise Comm100Error(
            f"A Knowledge Base named '{args.target_kb_name}' already exists: {existing['id']}. "
            "Use --reuse-existing-kb if you want to reuse it."
        )

    if existing:
        target_kb = existing
        log(f"Reusing existing KB: {target_kb['name']} ({target_kb['id']})")
    else:
        target_kb = create_kb(
            api_domain,
            access_token,
            args.target_kb_name,
            args.visibility,
            args.status,
            args.allow_rating,
            args.remove_powered_by,
        )
        log(f"Created KB: {target_kb['name']} ({target_kb['id']})")

    category_id_map = create_categories(
        api_domain,
        access_token,
        target_kb["id"],
        source_categories,
    )

    article_results = create_articles(
        api_domain,
        access_token,
        articles,
        category_id_map,
        target_kb["id"],
        args.encode_body_base64,
    )

    output = {
        "targetKb": target_kb,
        "sourceArticleFile": args.articles_file,
        "sourceCategoryCount": len(source_categories),
        "articleCount": len(article_results),
        "categoryIdMap": category_id_map,
        "articles": article_results,
    }
    write_result_file(args.output_file, output)
    log(f"Import complete. Summary written to {args.output_file}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Comm100Error as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
