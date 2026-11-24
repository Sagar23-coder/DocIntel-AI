# RAG engineering guide

DocIntel separates ingestion, retrieval and answer generation. `ingestion.py` extracts text, preserves PDF page numbers and splits content into 180-word chunks with 30-word overlap. `store.py` persists text and metadata in SQLite. SHA-256 detects identical files. The original uploaded binary is not retained by design; extracted text is sensitive and remains in local storage.

`retrieval.py` implements BM25: rare query terms are more informative, repeated terms have diminishing returns, and long passages are normalized by length. `semantic.py` calls the local Nomic embedding model and stores vectors in embedded Qdrant. The vector index can be rebuilt from SQLite. `advanced.py` combines lexical and semantic ranks using Reciprocal Rank Fusion and optionally applies a cross-encoder. Retrieval scores are not confidence probabilities.

`automatic.py` routes general and document-specific questions, using recent chat context and relevant document passages. `overview.py` selects representative evidence for document overview questions. `generation.py` invokes local LangChain/Ollama or the Groq cloud provider in `cloud.py`. Citations are checked against available evidence IDs; this is not a proof of factual entailment. `memory.py` provides bounded recall and explicitly saved memory. `knowledge.py` computes the PCA visualization from real stored embeddings. `benchmark.py` measures retrieval on an isolated synthetic corpus.

## Interview practice

- Why chunk documents? To make retrieval targeted and fit the context window.
- Why overlap? To reduce lost context around chunk boundaries.
- Why two stores? SQLite is the authoritative document store; Qdrant enables vector similarity retrieval.
- Why hybrid search? Exact terms and semantic similarity complement one another.
- Why RAG? Grounding can reduce hallucinations, but cannot guarantee accuracy. The Playground compares normal LLM generation with RAG.
- What is fine-tuning? Updating model parameters or adapters. It is separate from prompt engineering and retrieval. The optional LoRA script is an experiment, not an already-trained hosted model.
- What protects private data? Server-only API credentials, explicit cloud consent, scrypt credentials, expiring sessions, per-account storage isolation, transient guest context, bounded cloud quotas, isolated public document parsing and repository exclusion rules. Encryption at rest depends on the host volume.
