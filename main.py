from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
import os
import httpx
from groq import Groq
from fastembed import TextEmbedding
import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct, VectorParams, Distance
import uuid
from sqlalchemy import create_engine, Column, String, Text, DateTime
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime

load_dotenv()

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "https://codemind-ai-rosy.vercel.app"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

CLIENT_ID = os.getenv("GITHUB_CLIENT_ID")
CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET")
REDIRECT_URI = "http://localhost:8000/auth/callback"
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
class EmbeddingWrapper:
    def __init__(self):
        self.model = TextEmbedding("sentence-transformers/all-MiniLM-L6-v2")

    def encode(self, texts):
        return np.array(list(self.model.embed(texts)))


embedding_model = EmbeddingWrapper()
qdrant_client = QdrantClient(
    url=os.getenv("QDRANT_URL"),
    api_key=os.getenv("QDRANT_API_KEY"),
)
DATABASE_URL = os.getenv("DATABASE_URL")
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()

class QueryHistory(Base):
    __tablename__ = "query_history"
    id = Column(String, primary_key=True)
    query = Column(Text)
    answer = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(engine)

@app.get("/")
def home():
    return {"message": "CodeMind AI backend is running!"}

@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "github_configured": CLIENT_ID is not None
    }

@app.get("/login")
def login():
    github_auth_url = (
        f"https://github.com/login/oauth/authorize"
        f"?client_id={CLIENT_ID}"
        f"&redirect_uri={REDIRECT_URI}"
        f"&scope=repo"
    )
    return RedirectResponse(github_auth_url)

@app.get("/auth/callback")
async def auth_callback(code: str):
    async with httpx.AsyncClient() as client:
        token_response = await client.post(
            "https://github.com/login/oauth/access_token",
            data={
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "code": code,
                "redirect_uri": REDIRECT_URI,
            },
            headers={"Accept": "application/json"},
        )
        token_data = token_response.json()
        access_token = token_data.get("access_token")

        repos_response = await client.get(
            "https://api.github.com/user/repos",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        repos_data = repos_response.json()

    repo_names = [repo["name"] for repo in repos_data]

    return {
        "message": "Login successful!",
        "access_token": access_token,
        "your_repos": repo_names
    }

@app.get("/repo-files")
async def get_repo_files(owner: str, repo: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/",
            headers={"Authorization": f"token {token}"},
        )
        files_data = response.json()

    files_list = [
        {"name": item["name"], "type": item["type"], "path": item["path"]}
        for item in files_data
    ]

    return {"repo": repo, "files": files_list}
@app.get("/file-content")
async def get_file_content(owner: str, repo: str, path: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers={"Authorization": f"token {token}"},
        )
        file_data = response.json()

    import base64
    encoded_content = file_data.get("content", "")
    decoded_content = base64.b64decode(encoded_content).decode("utf-8")

    return {
        "file": file_data.get("name"),
        "content": decoded_content
    }
@app.get("/analyze-code")
async def analyze_code(owner: str, repo: str, path: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers={"Authorization": f"token {token}"},
        )
        file_data = response.json()

    import base64
    encoded_content = file_data.get("content", "")
    code_content = base64.b64decode(encoded_content).decode("utf-8")

    prompt = f"""You are a senior software engineer reviewing code.
Analyze the following code and provide:
1. A brief explanation of what it does
2. Any bugs or issues you find
3. Suggestions for improvement

Code:
{code_content}
"""

    chat_completion = groq_client.chat.completions.create(
        messages=[{"role": "user", "content": prompt}],
        model="openai/gpt-oss-20b",
    )

    ai_response = chat_completion.choices[0].message.content

    return {
        "file": file_data.get("name"),
        "ai_analysis": ai_response
    }
@app.get("/generate-tests")
async def generate_tests(owner: str, repo: str, path: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers={"Authorization": f"token {token}"},
        )
        file_data = response.json()

    import base64
    encoded_content = file_data.get("content", "")
    code_content = base64.b64decode(encoded_content).decode("utf-8")

    prompt = f"""You are a senior software engineer who writes high-quality unit tests.
Given the following code, write unit tests that cover the main functions and edge cases.
Use an appropriate testing framework based on the language of the code.
Only return the test code, with brief comments explaining each test.

Code:
{code_content}
"""

    chat_completion = groq_client.chat.completions.create(
        messages=[{"role": "user", "content": prompt}],
        model="openai/gpt-oss-20b",
    )

    ai_response = chat_completion.choices[0].message.content

    return {
        "file": file_data.get("name"),
        "generated_tests": ai_response
    }
@app.get("/chunk-and-embed")
async def chunk_and_embed(owner: str, repo: str, path: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers={"Authorization": f"token {token}"},
        )
        file_data = response.json()

    import base64
    encoded_content = file_data.get("content", "")
    code_content = base64.b64decode(encoded_content).decode("utf-8")

    # Split code into chunks of ~500 characters each
    chunk_size = 500
    chunks = [
        code_content[i:i + chunk_size]
        for i in range(0, len(code_content), chunk_size)
    ]

    # Convert each chunk into an embedding (list of numbers)
    embeddings = embedding_model.encode(chunks)

    return {
        "file": file_data.get("name"),
        "total_chunks": len(chunks),
        "first_chunk_preview": chunks[0] if chunks else "",
        "embedding_size": len(embeddings[0]) if len(embeddings) > 0 else 0
    }
@app.get("/index-repo-file")
async def index_repo_file(owner: str, repo: str, path: str, token: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers={"Authorization": f"token {token}"},
        )
        file_data = response.json()

    import base64
    encoded_content = file_data.get("content", "")
    code_content = base64.b64decode(encoded_content).decode("utf-8")

    chunk_size = 500
    chunks = [
        code_content[i:i + chunk_size]
        for i in range(0, len(code_content), chunk_size)
    ]

    embeddings = embedding_model.encode(chunks)

    collection_name = "codemind_chunks"

    # Create the collection if it doesn't exist yet
    if not qdrant_client.collection_exists(collection_name):
        qdrant_client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=384, distance=Distance.COSINE),
        )

    points = [
        PointStruct(
            id=str(uuid.uuid4()),
            vector=embeddings[i].tolist(),
            payload={
                "file": path,
                "repo": repo,
                "chunk_text": chunks[i],
            },
        )
        for i in range(len(chunks))
    ]

    qdrant_client.upsert(collection_name=collection_name, points=points)

    return {
        "file": path,
        "chunks_indexed": len(chunks),
        "message": "Successfully stored in Qdrant!"
    }
@app.get("/search-code")
async def search_code(query: str):
    collection_name = "codemind_chunks"

    # Convert the user's question into an embedding
    query_embedding = embedding_model.encode([query])[0]

    # Search Qdrant for the most similar chunks
    search_results = qdrant_client.query_points(
        collection_name=collection_name,
        query=query_embedding.tolist(),
        limit=3,
    )

    results = [
        {
            "file": point.payload.get("file"),
            "repo": point.payload.get("repo"),
            "similarity_score": point.score,
            "code_snippet": point.payload.get("chunk_text"),
        }
        for point in search_results.points
    ]

    return {"query": query, "results": results}
@app.get("/ask-repo")
async def ask_repo(query: str):
    collection_name = "codemind_chunks"

    query_embedding = embedding_model.encode([query])[0]

    search_results = qdrant_client.query_points(
        collection_name=collection_name,
        query=query_embedding.tolist(),
        limit=3,
    )

    # Combine the top matching code chunks into context for the AI
    context_chunks = [point.payload.get("chunk_text") for point in search_results.points]
    context_text = "\n\n---\n\n".join(context_chunks)

    prompt = f"""You are a senior software engineer who deeply understands this codebase.
A user asked the following question about the code:

Question: {query}

Here are the most relevant code snippets retrieved from the repository:

{context_text}

Based on these snippets, give a clear, direct answer to the user's question.
If the snippets don't fully answer it, say what you can tell from them anyway.
"""

    chat_completion = groq_client.chat.completions.create(
        messages=[{"role": "user", "content": prompt}],
        model="openai/gpt-oss-20b",
    )

    ai_answer = chat_completion.choices[0].message.content

    # Save this Q&A to the database
    db = SessionLocal()
    history_entry = QueryHistory(
        id=str(uuid.uuid4()),
        query=query,
        answer=ai_answer,
    )
    db.add(history_entry)
    db.commit()
    db.close()

    return {
        "query": query,
        "answer": ai_answer,
        "sources": [point.payload.get("file") for point in search_results.points]
    }
@app.get("/history")
def get_history():
    db = SessionLocal()
    history = db.query(QueryHistory).order_by(QueryHistory.created_at.desc()).all()
    db.close()

    return {
        "history": [
            {
                "id": entry.id,
                "query": entry.query,
                "answer": entry.answer,
                "created_at": str(entry.created_at)
            }
            for entry in history
        ]
    }