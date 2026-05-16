"""Create/update the Contoso policy search index and upload policy markdown.

This script is intended to run after `azd up` from scripts/postprovision.ps1.
It uses Microsoft Entra ID only: DefaultAzureCredential for Azure AI Search and
an AAD bearer token for the Foundry/Azure OpenAI embeddings REST API.

Required environment variables:
  AZURE_SEARCH_ENDPOINT
  AZURE_AI_PROJECT_ENDPOINT
Optional environment variables:
  AZURE_AI_EMBEDDING_DEPLOYMENT_NAME (default: text-embedding-3-small)
  POLICY_SEARCH_INDEX_NAME (default: contoso-policies)
  POLICY_DOCS_DIR (default: <repo>/knowledge/policies)

Run locally:
  python knowledge/upload_to_search.py
"""
from __future__ import annotations
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import quote
import requests
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    AzureOpenAIVectorizer,
    AzureOpenAIVectorizerParameters,
    HnswAlgorithmConfiguration,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SearchableField,
    SemanticConfiguration,
    SemanticField,
    SemanticPrioritizedFields,
    SemanticSearch,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INDEX_NAME = "contoso-policies"
DEFAULT_POLICY_DIR = REPO_ROOT / "knowledge" / "policies"
DEFAULT_EMBEDDING_DEPLOYMENT = "text-embedding-3-small"
EMBEDDING_SCOPE = "https://cognitiveservices.azure.com/.default"
EMBEDDING_API_VERSION = "2024-08-01-preview"
VECTOR_DIMS = 1536
VECTOR_PROFILE = "content-vector-profile"
HNSW_CONFIG = "content-hnsw"
VECTORIZER_NAME = "content-vectorizer"
SEMANTIC_CONFIG = "policy-semantic-config"
def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
def derive_account_endpoint(project_endpoint: str) -> str:
    marker = "/api/projects/"
    if marker not in project_endpoint:
        raise ValueError(
            "AZURE_AI_PROJECT_ENDPOINT must look like "
            "https://<account>.services.ai.azure.com/api/projects/<project>"
        )
    return project_endpoint.split(marker, 1)[0].rstrip("/") + "/"
def embedding_url(account_endpoint: str, deployment: str) -> str:
    encoded_deployment = quote(deployment, safe="")
    return (
        f"{account_endpoint}openai/deployments/{encoded_deployment}"
        f"/embeddings?api-version={EMBEDDING_API_VERSION}"
    )
def build_index(index_name: str, account_endpoint: str, embedding_deployment: str) -> SearchIndex:
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=True),
        SearchableField(name="title", type=SearchFieldDataType.String, sortable=True),
        SearchableField(name="content", type=SearchFieldDataType.String),
        SimpleField(name="source", type=SearchFieldDataType.String, filterable=True, sortable=True),
        SimpleField(name="source_url", type=SearchFieldDataType.String),
        SimpleField(
            name="last_updated",
            type=SearchFieldDataType.DateTimeOffset,
            filterable=True,
            sortable=True,
        ),
        SearchField(
            name="content_vector",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=VECTOR_DIMS,
            vector_search_profile_name=VECTOR_PROFILE,
        ),
    ]
    # HNSW config + vector profile + integrated vectorizer.
    # The integrated vectorizer is required by Foundry's built-in AzureAISearchTool
    # which sends queries with type=vector_semantic_hybrid: AI Search needs to be
    # able to embed the user's question itself at query time.
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name=HNSW_CONFIG)],
        profiles=[
            VectorSearchProfile(
                name=VECTOR_PROFILE,
                algorithm_configuration_name=HNSW_CONFIG,
                vectorizer_name=VECTORIZER_NAME,
            )
        ],
        vectorizers=[
            AzureOpenAIVectorizer(
                vectorizer_name=VECTORIZER_NAME,
                # No api_key — AI Search uses its system-assigned MI to call Foundry
                # embeddings. Requires the Search service MI to have
                # Cognitive Services OpenAI User on the Foundry account, which is
                # granted by infra/modules/_resources.bicep.
                parameters=AzureOpenAIVectorizerParameters(
                    resource_url=account_endpoint.rstrip("/"),
                    deployment_name=embedding_deployment,
                    model_name=embedding_deployment,
                ),
            )
        ],
    )
    # The semantic configuration tells semantic ranker which text fields carry meaning.
    semantic_search = SemanticSearch(
        default_configuration_name=SEMANTIC_CONFIG,
        configurations=[
            SemanticConfiguration(
                name=SEMANTIC_CONFIG,
                prioritized_fields=SemanticPrioritizedFields(
                    title_field=SemanticField(field_name="title"),
                    content_fields=[SemanticField(field_name="content")],
                    keywords_fields=[SemanticField(field_name="source")],
                ),
            )
        ],
    )
    return SearchIndex(
        name=index_name,
        fields=fields,
        vector_search=vector_search,
        semantic_search=semantic_search,
    )
def first_h1(markdown: str, fallback: str) -> str:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or fallback
    return fallback
def relative_source(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path.resolve())
def document_id(path: Path) -> str:
    return hashlib.sha256(relative_source(path).encode("utf-8")).hexdigest()
def iso_mtime(path: Path) -> str:
    dt = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")
def embed_text(session: requests.Session, url: str, token: str, text: str) -> list[float]:
    # Foundry embeddings are called as raw REST because the account URL is derived
    # from the project endpoint and authenticated with an AAD cognitive-services token.
    response = session.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"input": [text]},
        timeout=60,
    )
    response.raise_for_status()
    data = response.json().get("data", [])
    if not data or "embedding" not in data[0]:
        raise RuntimeError("Embeddings response did not include an embedding vector.")
    vector = data[0]["embedding"]
    if len(vector) != VECTOR_DIMS:
        raise RuntimeError(f"Expected {VECTOR_DIMS} embedding dimensions, got {len(vector)}.")
    return vector
def load_documents(
    paths: Iterable[Path],
    session: requests.Session,
    embeddings_endpoint: str,
    token: str,
) -> list[dict[str, object]]:
    documents: list[dict[str, object]] = []
    for path in paths:
        content = path.read_text(encoding="utf-8")
        source = path.name
        print(f"Embedding {source}...")
        documents.append(
            {
                "id": document_id(path),
                "title": first_h1(content, path.stem),
                "content": content,
                "source": source,
                "source_url": relative_source(path),
                "last_updated": iso_mtime(path),
                "content_vector": embed_text(session, embeddings_endpoint, token, content),
            }
        )
    return documents
def main() -> int:
    search_endpoint = require_env("AZURE_SEARCH_ENDPOINT").rstrip("/")
    project_endpoint = require_env("AZURE_AI_PROJECT_ENDPOINT")
    deployment = os.environ.get("AZURE_AI_EMBEDDING_DEPLOYMENT_NAME", DEFAULT_EMBEDDING_DEPLOYMENT).strip()
    index_name = os.environ.get("POLICY_SEARCH_INDEX_NAME", DEFAULT_INDEX_NAME).strip() or DEFAULT_INDEX_NAME
    docs_dir = Path(os.environ.get("POLICY_DOCS_DIR", str(DEFAULT_POLICY_DIR))).expanduser().resolve()
    if not docs_dir.is_dir():
        raise FileNotFoundError(f"Policy docs directory does not exist: {docs_dir}")
    markdown_paths = sorted(docs_dir.glob("*.md"))
    if not markdown_paths:
        raise RuntimeError(f"No markdown policy files found in {docs_dir}")
    credential = DefaultAzureCredential()
    account_endpoint = derive_account_endpoint(project_endpoint)
    embeddings_endpoint = embedding_url(account_endpoint, deployment)
    token = credential.get_token(EMBEDDING_SCOPE).token
    print(f"Search endpoint: {search_endpoint}")
    print(f"Index: {index_name}")
    print(f"Policy docs: {docs_dir}")
    print(f"Embedding deployment: {deployment}")
    index_client = SearchIndexClient(endpoint=search_endpoint, credential=credential)
    print("Creating or updating search index...")
    index_client.create_or_update_index(build_index(index_name, account_endpoint, deployment))
    with requests.Session() as session:
        documents = load_documents(markdown_paths, session, embeddings_endpoint, token)
    search_client = SearchClient(endpoint=search_endpoint, index_name=index_name, credential=credential)
    print(f"Uploading {len(documents)} document(s)...")
    results = search_client.upload_documents(documents)
    failures = [r for r in results if not getattr(r, "succeeded", False)]
    if failures:
        details = ", ".join(f"{r.key}: {getattr(r, 'error_message', 'unknown error')}" for r in failures)
        raise RuntimeError(f"Failed to upload one or more documents: {details}")
    print(f"Uploaded {len(documents)} policy document(s) to '{index_name}'.")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
