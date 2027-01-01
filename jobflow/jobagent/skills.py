"""
Skill vocabulary used to read job descriptions and resumes the same way.

Each canonical skill has the phrases that mean it. A resume skill that is not in
this table is still matched by its own name.
"""

import re
from typing import Dict, Iterable, List, Set

SKILL_ALIASES: Dict[str, List[str]] = {
    "Python": ["python"],
    "LLM": ["llm", "llms", "large language model", "large language models", "foundation model", "gpt", "genai", "generative ai", "gen ai"],
    "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented generation"],
    "AI Agents": ["agent", "agents", "agentic", "multi-agent", "ai agents", "autonomous agents"],
    "LangChain": ["langchain", "langsmith"],
    "LangGraph": ["langgraph"],
    "LlamaIndex": ["llamaindex", "llama index"],
    "Tool Calling": ["tool calling", "function calling", "tool use", "tool-calling", "function-calling"],
    "MCP": ["mcp", "model context protocol"],
    "Prompt Engineering": ["prompt engineering", "prompting", "prompt design", "context engineering"],
    "LLM Evaluation": ["evaluation", "evals", "eval harness", "hallucination", "llm evaluation", "golden set"],
    "Vector Databases": ["vector database", "vector databases", "vector db", "vector store", "faiss", "chromadb", "chroma", "pinecone", "weaviate", "qdrant", "pgvector", "milvus"],
    "Embeddings": ["embedding", "embeddings", "sentence-transformers", "sentence transformers"],
    "Fine-tuning": ["fine-tuning", "fine tuning", "finetuning", "lora", "qlora", "peft", "rlhf"],
    "FastAPI": ["fastapi"],
    "REST APIs": ["rest api", "rest apis", "restful", "api integration", "apis"],
    "Docker": ["docker", "containerized", "containers", "containerised"],
    "Kubernetes": ["kubernetes", "k8s"],
    "CI/CD": ["ci/cd", "ci cd", "github actions", "continuous integration"],
    "MLOps": ["mlops", "model monitoring", "model versioning", "mlflow", "llmops"],
    "AWS": ["aws", "amazon web services", "ec2", "s3", "sagemaker", "bedrock", "lambda"],
    "GCP": ["gcp", "google cloud", "vertex ai", "bigquery"],
    "Azure": ["azure", "azure openai"],
    "SQL": ["sql", "postgresql", "postgres", "mysql", "sqlite", "relational database", "relational databases"],
    "MongoDB": ["mongodb", "mongo"],
    "PyTorch": ["pytorch", "torch"],
    "TensorFlow": ["tensorflow", "keras"],
    "Scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "Hugging Face": ["hugging face", "huggingface", "transformers"],
    "NLP": ["nlp", "natural language processing"],
    "Computer Vision": ["computer vision", "image recognition", "opencv"],
    "Machine Learning": ["machine learning", "ml models", "ml model", "predictive model"],
    "Pandas": ["pandas", "numpy"],
    "Spark": ["spark", "pyspark", "databricks"],
    "Airflow": ["airflow"],
    "Data Pipelines": ["etl", "data pipeline", "data pipelines", "data engineering"],
    "Snowflake": ["snowflake"],
    "Power BI": ["power bi", "powerbi", "dax"],
    "Streamlit": ["streamlit"],
    "JavaScript/TypeScript": ["javascript", "typescript", "node.js", "nodejs"],
    "React/Next.js": ["react", "next.js", "nextjs"],
    "Voice AI": ["voice agent", "voice ai", "vapi", "twilio", "speech-to-text", "whisper", "tts", "asr"],
    "Web Automation": ["playwright", "selenium", "web scraping", "browser automation"],
    "n8n": ["n8n", "zapier", "make.com"],
    "Go": [r"\bgolang\b", r"\bgo\b(?= |,)"],
    "Java": ["java"],
    "Rust": ["rust"],
    "Linux": ["linux", "bash"],
    "Git": ["git", "github", "version control"],
    "Testing": ["pytest", "unit test", "unit tests", "testing"],
    "Observability": ["observability", "logging", "tracing", "monitoring"],
    "Client Delivery": ["stakeholder", "stakeholders", "client-facing", "customer-facing", "clients", "forward deployed", "forward-deployed", "solution architecture"],
}

# Resume skill names that map onto a canonical skill above.
RESUME_TO_CANONICAL = {
    "llm applications": "LLM", "agentic ai": "AI Agents", "multi-agent orchestration": "AI Agents",
    "tool / function calling": "Tool Calling", "hybrid search (bm25 + dense)": "Vector Databases",
    "faiss": "Vector Databases", "chromadb": "Vector Databases", "openai": "LLM",
    "groq": "LLM", "google gemini": "LLM", "llama 3": "LLM", "mistral": "LLM", "ollama": "LLM",
    "voice agents (vapi)": "Voice AI", "whisper": "Voice AI", "sentence-transformers": "Embeddings",
    "github actions (ci/cd)": "CI/CD", "mlflow": "MLOps", "aws (ec2, rds)": "AWS", "postgresql": "SQL",
    "mysql": "SQL", "sqlite": "SQL", "etl pipelines": "Data Pipelines", "apache airflow": "Airflow",
    "numpy": "Pandas", "dax": "Power BI", "next.js / react": "React/Next.js",
    "javascript / typescript": "JavaScript/TypeScript", "playwright": "Web Automation", "selenium": "Web Automation",
    "pytest": "Testing", "structured logging": "Observability", "regression & classification": "Machine Learning",
    "feature engineering": "Machine Learning", "statistical modeling": "Machine Learning",
    "client discovery & requirements": "Client Delivery", "solution architecture": "Client Delivery",
    "poc-to-production delivery": "Client Delivery", "stakeholder demos & training": "Client Delivery",
    "llm evaluation": "LLM Evaluation", "recall@k / mrr evaluation": "LLM Evaluation",
}


def _pattern(alias: str) -> str:
    if alias.startswith(r"\b") or "(?=" in alias:
        return alias
    return r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])"


_COMPILED = {skill: [re.compile(_pattern(a), re.I) for a in aliases] for skill, aliases in SKILL_ALIASES.items()}


def skills_in_text(text: str) -> Set[str]:
    """Canonical skills a piece of text mentions."""
    return {skill for skill, patterns in _COMPILED.items() if any(p.search(text) for p in patterns)}


def resume_skills(resume: Dict) -> Set[str]:
    """Canonical skills the resume backs up: its skills list plus what its bullets and projects mention."""
    found: Set[str] = set()
    for name in resume.get("skills", []):
        key = name.lower()
        found.add(RESUME_TO_CANONICAL.get(key, next((s for s in SKILL_ALIASES if s.lower() == key), name)))
    text_parts: List[str] = [resume.get("summary", "")]
    for job in resume.get("experience", []):
        text_parts += job.get("responsibilities", [])
    for project in resume.get("projects", []):
        text_parts.append(project.get("description", ""))
        text_parts += project.get("technologies", [])
    found |= skills_in_text(" ".join(text_parts))
    return found


def ordered(skills: Iterable[str]) -> List[str]:
    order = list(SKILL_ALIASES)
    return sorted(skills, key=lambda s: order.index(s) if s in order else len(order))


# How a canonical skill reads inside a sentence.
PHRASES = {
    "LLM": "LLM applications", "RAG": "RAG systems", "AI Agents": "agentic workflows", "Tool Calling": "tool calling",
    "LLM Evaluation": "LLM evaluation", "Prompt Engineering": "prompt engineering", "Vector Databases": "vector search",
    "Embeddings": "embeddings", "REST APIs": "REST APIs", "CI/CD": "CI/CD", "Machine Learning": "machine learning",
    "Data Pipelines": "data pipelines", "Observability": "observability", "Client Delivery": "client-facing delivery",
    "Voice AI": "voice agents", "Web Automation": "browser automation", "Testing": "testing",
}


def phrase(skill: str) -> str:
    return PHRASES.get(skill, skill)


def join_phrases(skills, limit: int = 4) -> str:
    items = [phrase(s) for s in skills[:limit]]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
