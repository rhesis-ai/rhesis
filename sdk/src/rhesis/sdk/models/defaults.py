"""
Canonical default model identifiers in unified provider/name form.

All defaults are stored as full model ids (e.g. "vertex_ai/gemini-3.1-flash-lite").
Use _model_name(full_id) to get the name part when calling provider constructors.
"""

# Default when get_model() is called with no arguments (language)
DEFAULT_LANGUAGE_MODEL = "rhesis/rhesis"

# Default when requesting an embedding with no arguments
DEFAULT_EMBEDDING_MODEL = "rhesis/rhesis-embedding"

# Per-provider default language models (full id: provider/name)
DEFAULT_LANGUAGE_MODELS = {
    "rhesis": "rhesis/rhesis",
    "anthropic": "anthropic/claude-4",
    "cohere": "cohere/command-r-plus",
    "gemini": "gemini/gemini-3.1-flash-lite",
    "groq": "groq/llama3-8b-8192",
    "huggingface": "huggingface/meta-llama/Llama-2-7b-chat-hf",
    "lmformatenforcer": "lmformatenforcer/meta-llama/Llama-2-7b-chat-hf",
    "meta_llama": "meta_llama/Llama-3.3-70B-Instruct",
    "mistral": "mistral/mistral-medium-latest",
    "ollama": "ollama/llama3.1",
    "openai": "openai/gpt-6-luna",
    "openrouter": "openrouter/openai/gpt-6-luna",
    "perplexity": "perplexity/sonar-pro",
    "polyphemus": "polyphemus/polyphemus-default",
    "replicate": "replicate/llama-2-70b-chat",
    "together_ai": "together_ai/togethercomputer/llama-2-70b-chat",
    "vertex_ai": "vertex_ai/gemini-3.1-flash-lite",
    "azure_ai": "azure_ai/command-r-plus",
    "azure": "azure/gpt-4o",
    "bedrock": "bedrock/us.anthropic.claude-sonnet-4-5-20250929-v1:0",
}

# Per-provider default decision models (full id: provider/name)
DEFAULT_DECISION_MODELS = {
    "jev": "jev/jev-latest",
}

# Per-provider default embedding models (full id: provider/name)
DEFAULT_EMBEDDING_MODELS = {
    "rhesis": "rhesis/rhesis-embedding",
    "openai": "openai/text-embedding-3-small",
    "gemini": "gemini/gemini-embedding-001",
    "vertex_ai": "vertex_ai/text-embedding-005",
    "bedrock": "bedrock/amazon.titan-embed-text-v2:0",
}


def parse_model_id(full_id: str) -> tuple[str, str]:
    """Split a full model id into (provider, model_name).

    Args:
        full_id: Unified model id, e.g. "vertex_ai/gemini-3.1-flash-lite"

    Returns:
        (provider, model_name), e.g. ("vertex_ai", "gemini-3.1-flash-lite")
    """
    if not full_id:
        return "", ""
    if "/" in full_id:
        parts = full_id.split("/", 1)
        return parts[0], parts[1]
    return full_id, ""


def model_name_from_id(full_id: str) -> str:
    """Return the model name part of a full model id (after the first slash)."""
    return parse_model_id(full_id)[1]
