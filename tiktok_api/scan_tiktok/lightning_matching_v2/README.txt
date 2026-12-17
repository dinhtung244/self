Lightning Lab — offline matching V2
1. Extract the ZIP into scan_tiktok. From scan_tiktok run:
python3 lightning_matching_v2/semantic_matching.py --input lightning_matching_v2/research_prepared_v2 --output semantic_results_v2 --device mps --batch-size 32
Use the same environment as the previous semantic run. The first model load may download model weights if not cached; no paid API calls. CPU fallback: --device cpu.
2. Send semantic_results_v2/semantic_summary.json and semantic_results_v2/top_candidates.jsonl for evaluation before any new Facebook crawl.
3. coverage.csv is a preliminary retrieval coverage report, not a verified match report. Literal phrases can occur incidentally and absent phrases do not prove irrelevance. All scores and pairs are unreviewed.
4. review/unassigned_cluster_candidates.jsonl is an offline TF-IDF top-3 shortlist for the 26,087 unassigned products; no automatic membership changes. It may suggest unrelated existing types for out-of-scope or genuinely new product types.
5. This bundle contains semantic matching inputs only, not a database-import package or all original media. Keep the two original all_ads.json files, both keyword result files, and the previous research_increment_v2 files unchanged. Rebuild with prepare_matching_v2.py using the two raw ad files and the extracted research_increment_v2 folder. review_unassigned.py uses scikit-learn and numpy; prepare_matching_v2.py uses rapidfuzz.
