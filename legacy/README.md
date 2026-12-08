# Legacy scripts

Kept for reproducibility; not used by the app or CI.

- `run_llm_only.py`, `run_adaptive.py`: produced the LLM numbers in Papers 1–2
  (local Ollama, Llama 3.2 3B, temperature 0, Nov 2026). Ollama has since been
  removed from the project, so these need Ollama installed to run again.
  Archived outputs: `paper_results/ollama_llama3.2/`.
- `compare_models.py`: early multi-provider comparison tool; replaced in Phase 4.