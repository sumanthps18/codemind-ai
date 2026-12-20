# Retrieval, answers, and evaluation

CodeMind retrieves code from one indexed repository at a time. The API authenticates the user, checks ownership, and waits for a ready index before looking up evidence. The repository filter also applies to metadata queries and import traversal.

## Choose a runtime

The default development configuration uses deterministic hashed identifier features and displays matching excerpts. This mode works without a model download or an API key. For semantic retrieval, install the additional dependencies in both the API and worker environments. Run commands from `backend/` with its Python environment active.

```sh
python -m pip install -r requirements-ai.txt
```

Use matching backend settings in both processes.

```dotenv
EMBEDDING_PROVIDER=sentence-transformers
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
EMBEDDING_DIM=384
RERANKER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
LLM_PROVIDER=evidence
```

Keep all provider credentials in the API server's secret store. Each account starts in **Evidence only**. A user can change the answer preference in Settings, then select **Save changes**. Consent to Gemini and consent to an OpenAI-compatible model are separate. Switching back to **Evidence only** stops future model calls across repositories.

For direct Gemini, create an API key for a [Google AI Studio](https://aistudio.google.com/apikey) Free Tier project with billing disabled. Store it as `GEMINI_API_KEY` and set `LLM_PROVIDER=gemini`. The server uses Google's native generateContent endpoint and structured JSON responses. It ignores the OpenAI-compatible key, model and base URL. A failed request falls back to the index without forwarding evidence to a second provider. If Google requests [project verification](https://aistudio.google.com/docs/verification), complete the mobile verification in AI Studio. Check [free-tier availability](https://aistudio.google.com/docs/pricing#gemini-35-flash-lite) before changing the model.

If Gemini returns HTTP 503, the API can retry once after a short pause when enough time remains. A second failure, a long retry delay, a timeout or a quota error returns indexed evidence. CodeMind never switches to another provider automatically.

Google may use free-tier inputs and outputs to improve its products, and human reviewers may read them. Keep **Evidence only** for sensitive, confidential or personal information. See the [unpaid service terms](https://aistudio.google.com/docs/terms#unpaid-services).

For OpenAI-compatible generation, set `LLM_PROVIDER=openai` and supply `LLM_API_KEY`. The provider must accept OpenAI-style chat completions and JSON object responses. The client uses `max_tokens` for Vercel AI Gateway and `max_completion_tokens` for other compatible endpoints.

For Vercel AI Gateway set `LLM_BASE_URL=https://ai-gateway.vercel.sh/v1`, use a provider-qualified `LLM_MODEL` such as `openai/gpt-4.1-mini`, and put the **gateway key** in the backend's `LLM_API_KEY`. Check the team's [model eligibility and credit balance](https://vercel.com/docs/ai-gateway/pricing) first. A provider-specific key and a Gateway key are separate credentials. Changing the chat settings does not require reindexing.

| Setting | Behavior |
| --- | --- |
| `EMBEDDING_PROVIDER` | `hash` for offline lexical tests, `sentence-transformers` for PyTorch, or `onnx` for CPU MiniLM on Render. |
| `EMBEDDING_MODEL` | Defaults to `sentence-transformers/all-MiniLM-L6-v2`. Choose a trusted public model or a reviewed local directory. |
| `EMBEDDING_DIM` | Defaults to 384. The model and PostgreSQL vector column must have identical dimensions. |
| `RERANKER_MODEL` | Empty by default. Set a single-score CrossEncoder model to enable neural reranking on the API. |
| `LLM_PROVIDER` | Defaults to `evidence`. Remote options are `gemini` and `openai`. |
| `GEMINI_MODEL` | The direct Gemini model defaults to `gemini-3.5-flash-lite`. |
| `LLM_BASE_URL` | Defaults to `https://api.openai.com/v1`. The client appends `/chat/completions`. Use only a trusted endpoint. |
| `LLM_MODEL` | Defaults to `gpt-4.1-mini`. |

A change to the embedding provider, model identifier or dimension invalidates existing vectors. Reindex each repository after a change. If changing dimensions on an existing PostgreSQL database, first plan a migration for the vector column and any vector index. Changing the environment variable alone leaves the old database schema in place. Changing the generator or reranker does not invalidate embeddings.

If an optional cross-encoder cannot load, the API logs a warning and retains the hybrid ranking. If the configured embedding model cannot load, retrieval reports a service error. Restore the model or reindex with another compatible model before retrying.

## Free deployment

Install `requirements-onnx.txt` and run `python download_model.py` in backend/. The downloader verifies a pinned quantized MiniLM model and tokenizer. This provider requires dimension 384. It batches four inputs, masks padding before mean pooling and normalizes each vector. The model fingerprint includes the upstream revision. The PyTorch provider remains available for other models. Switching backends requires reindexing.

PostgreSQL uses cosine distance with a pgvector HNSW index. Because the index spans repositories, ownership and metadata filters can leave fewer eligible results than requested. In that case the API repeats the sort exactly over the same authorized scope. A GIN index supports keyword ranking.

Both MiniLM inference paths use the same semantic scoring rules. With a meaningful query, a cosine similarity of at least 0.4 can admit a paraphrase without matching keywords. This threshold is a heuristic. Hash embeddings always need other evidence to qualify.

## From repository to answer

1. **Index files.** The worker in `app/workers/indexing.py` reads the selected GitHub commit or ZIP. It skips unchanged files by hash when the indexing configuration is compatible. It updates resolved imports for retained files and publishes a replacement index in a transaction. A failed index is unavailable for retrieval until a successful retry.
2. **Parse and split.** Tree-sitter handles Python, JavaScript, TypeScript and TSX. Other accepted text formats remain searchable. The chunker prefers declaration boundaries and leading comments. Large blocks use windows of up to 64 lines, a target of 1,800 characters and up to five overlapping lines. A long individual line may exceed that target.
3. **Embed.** The worker adds the path, language and symbol to each passage. It sends groups of up to 64 to the embedding adapter. Sentence Transformers encodes batches of 32 and normalizes vectors. PostgreSQL stores one pgvector value per chunk. SQLite development runs store vectors as JSON and score them locally.
4. **Retrieve.** The question rewriter splits identifiers, expands a small vocabulary of developer terms and uses the previous question for follow-ups. PostgreSQL combines up to 36 nearest cosine-distance matches with up to 36 full-text matches. Questions about routes can add chunks containing parsed endpoints. Source names, matched terms and similarity contribute to the ranking. With a cross-encoder enabled, the top 30 candidates receive a second ranking combined by reciprocal rank fusion.
5. **Expand and bound context.** Selected queries follow resolved imports and reverse imports for up to two hops. Retrieval prioritizes distinct paths and includes at most seven excerpts totaling up to 13,000 code characters. Exact path filters keep retrieval inside the chosen file. Filters for language, extension, class or function also constrain the graph search.
6. **Return verifiable references.** In generation mode, the service sends a JSON payload containing the question and numbered excerpts. Gemini selects supporting IDs separately for each paragraph from a list limited to the retrieved excerpts. The server checks those IDs, numbers the references and maps them to indexed paths, line ranges and the active revision. A retained chunk may have been created at an earlier revision. Its citation uses the current repository SHA. The API rechecks the repository before saving the result.

A chat request can constrain retrieval directly. The following example assumes repository 1 has a Python file at the given path.

```json
{
  "repository_id": 1,
  "question": "Where does login look up the account?",
  "filters": {"path": "api.py", "language": "Python", "function": "login", "file_type": "py"}
}
```

Send this body to `POST /api/chat` in an authenticated session. All filter fields are optional, including `class_name`. Symbol filters match declared spans, so a matched method can return the enclosing class chunk.

| Response mode | What the result means |
| --- | --- |
| `llm` | The provider returned structured text with recognized citation IDs. Check the linked lines to validate the explanation. |
| `evidence` | The service summarizes parsed declarations, calls, routes and imports from up to three matching passages. It reports a failed model request or invalid citations if applicable. Bug reports can include rule-based debugging suggestions. Explicit route lists use a separate limit. |
| `insufficient` | Retrieval found no usable context or the provider explicitly abstained. Try a narrower question or check exclusions and indexing status. |

### Answers from the index

Full repository-relative paths and declared symbol names are looked up separately within the permitted search scope. A new topic starts a fresh search. A short follow-up such as “Where is it called?” can use the previous question. Questions about the stack, entry points and folders each use their own part of the index. Active filters stay visible below the conversation. Use **Clear** before asking about the whole project again.

When a model request fails, the response identifies the failure category and includes the upstream HTTP status when available. HTTP 401 suggests checking the server credential and endpoint. For 402 or 429 check credit availability or usage limits. For 403 or 404 check access and the provider-qualified model name. Malformed replies and invalid references have separate messages. Logs omit provider error bodies, URLs and credentials. The original fallback remains in chat history. Send a new question to test a configuration change.

Vercel can return HTTP 403 with `customer_verification_required` even for a model eligible for free credits. This is an account-level check. The [Gateway FAQ](https://vercel.com/docs/ai-gateway/faq) distinguishes it from an unsupported model or a team access policy. You can keep using Evidence only without adding a payment method.

For “What does login call?”, CodeMind checks for complete symbol spans inside the cited passages. It only names a resolved import when the import appears in a cited excerpt and its target is also in the results. A static call name cannot establish which implementation runs. For unfiltered architecture questions, a separate summary uses repository file counts, dependency hints, directory names and possible entry points from the same indexed revision.

“Find all API endpoints” queries indexed route declarations directly, even for users who opted into generation. Each citation opens the declaration line. The list shows at most 50 declarations within a 12,000-character budget and reports omitted results. Narrow it by path, extension or language. Questions about particular endpoints and class or function filters use hybrid retrieval. Dynamic paths and router prefixes may be missing.

## Privacy and limitations

- Source files, chunks, vectors, chat turns, excerpt snippets and investigation records persist in the backend database. ZIP imports retain their archive for reindexing. Restrict database access, backups and logs accordingly.
- Embeddings and cross-encoder inference run locally. The first model load can contact the model registry. With remote generation enabled, the configured provider can receive questions, a preceding question, excerpts, paths, symbols, revision information and portions of user-submitted logs. Review the provider's data-handling terms before enabling it for private repositories.
- File exclusions and pattern-based redaction reduce accidental disclosure. They cannot identify every secret. Remove credentials and personal data from source, archives, prompts and logs before submission. Use evidence mode when source must stay within your deployment.
- The system prompt marks repository content and logs as untrusted. Generated answers cannot invoke execution tools. Citation checks constrain source IDs and reject common fabricated references. They cannot prove each claim follows from its excerpt. Treat generated fixes and inferred relationships as hypotheses and inspect the underlying lines.
- Static analysis can miss dynamic imports, framework conventions and runtime dispatch. A bounded answer may omit relevant code. Use the architecture and file views for broader inspection. Hash collisions, model truncation and heuristic query expansion can affect ranking.

## Evaluate an index

Use a private, untracked JSONL file with one labelled case per line. Label against a known revision and retain that revision identifier alongside your results. Each reference uses a repository-relative path and inclusive, one-based line numbers. Empty references mark questions that should lead to abstention.

```jsonl
{"question":"Where is login implemented?","references":[{"path":"api.py","start_line":2,"end_line":3}],"required_facts":[["login","sign in"],["lookup"]]}
{"question":"Where is the satellite controller?","references":[]}
```

Run the standalone CLI using an authorized database connection and a ready repository owned by the chosen user. Replace the example path and IDs.

```sh
python -m app.rag.evaluation /path/to/cases.jsonl --user-id 1 --repository-id 1
```

By default the CLI uses evidence mode. Add `--generate` to allow the configured generator subject to the account preference. This may transmit code externally and incur charges. The CLI prints per-case metrics and means without creating conversations.

| Metric | Interpretation |
| --- | --- |
| `retrieval_ms` | Time through retrieval, reranking and context selection, excluding answer generation. Initial model loading can affect the first case. |
| `reciprocal_rank` | Reciprocal of the first passage rank overlapping an expected path and line span. Excluded for abstention cases. |
| `recall` | Fraction of labelled spans touched by at least one retrieved passage. |
| `context_line_precision` | Fraction of selected passage lines inside labelled spans. Overlapping chunks contribute separately. |
| `citation_precision` | Fraction of returned source ranges overlapping at least one labelled span on the same path. |
| `answer_rubric_pass` | One for correct abstention or for matching at least one literal phrase in every required group outside fenced code. Missing rubrics for answerable cases are excluded from the mean. |

For empty targets, recall rewards an empty result. Precision rewards an empty selection only when no references were expected. The literal rubric is a reproducible proxy. Review factual accuracy manually, especially for paraphrases, negation and causal explanations.

## Operating model-backed deployments

Both API and worker processes need their own access to the embedding model. The API also loads the reranker when configured. Each process caches model instances in memory. Start with one process per service, measure peak memory and request latency on representative repositories, then adjust concurrency. Avoid multiplying model copies through excessive web workers. A dedicated background worker keeps indexing work independent of web request deadlines.

A local CPU smoke test with Python 3.13.5 and Sentence Transformers 5.7.0 encoded two synthetic code samples with `all-MiniLM-L6-v2`. It produced two 384-dimensional vectors with the first squared norm approximately 1.00000013. The configured MiniLM cross-encoder ranked a login function above a geometry function for a session creation query. The two downloaded model weight files totaled about 182 MB, excluding dependencies, tokenizer files and runtime memory. This checks basic compatibility. It does not establish retrieval quality or throughput on a real project.

For faster restarts, prefetch reviewed model snapshots into a persistent cache and set `HF_HOME` consistently. Use `HF_HUB_OFFLINE=1` after confirming every required model is cached. If memory is constrained, disable the optional cross-encoder first and compare retrieval metrics before changing the embedding provider.
