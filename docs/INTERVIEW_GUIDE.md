# Interview guide — DocIntel AI

**What did you build?** A guest-capable and account-isolated document retrieval and question-answering workspace. Explain ingestion, chunks and metadata, BM25 lexical search, Nomic embeddings and Qdrant, RRF, optional cross-encoder, LangChain/Ollama or Groq generation and evidence inspection.

**Why RAG rather than asking the model directly?** A model can hallucinate or lack document-specific facts. Retrieval supplies relevant context. RAG does not guarantee correctness, so the UI exposes evidence and abstention. The playground tests both approaches using the same question.

**Why hybrid search?** BM25 can find exact terms; dense vectors can find semantically similar language. RRF combines ranks without assuming raw scores are calibrated. Cross-encoder rescoring is optional and trades latency for possible relevance gains.

**What is a vector database?** It stores embeddings and supports similarity search. SQLite remains the authoritative source of document text; vector metadata maps hits back to chunks.

**What do citations prove?** Citation IDs are checked against available passages; that does not establish whether every claim is entailed. Manually inspect evidence.

**How do you evaluate?** Use labelled queries, fixed K, and the same corpus to compare methods. Recall@K, Precision@K, MRR measure retrieval; timing measures observed runtime. Answer quality and appropriate abstention are separate. The included fixture is a small workflow demonstration, not a broad benchmark.

**What is fine-tuning?** LoRA trains a small set of adapter parameters while retaining frozen base weights. It differs from RAG, prompting and retrieval tuning. The optional experiment is separate from the running Ollama model. Explain its train/test split, completion-only loss and measured comparison after actually executing it.

**What would you improve?** Larger evaluation dataset, verified claim-level faithfulness, document-answer streaming, OCR, independent penetration testing, MFA and account recovery, scalable indexing, stronger untrusted document handling, better model selection, production deployment validation. Do not imply these are already implemented.
