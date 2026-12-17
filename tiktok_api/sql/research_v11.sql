ALTER TABLE research.product_clusters ADD COLUMN IF NOT EXISTS dataset_version text;
CREATE TABLE IF NOT EXISTS research.classifications (
 product_id text PRIMARY KEY REFERENCES research.tiktok_products,
 classification_status text NOT NULL, category_id text REFERENCES research.categories,
 cluster_id text REFERENCES research.product_clusters, family text,
 verified boolean NOT NULL DEFAULT false, evidence jsonb NOT NULL, dataset_version text NOT NULL
);
CREATE TABLE IF NOT EXISTS research.versioned_matches (
 cluster_id text REFERENCES research.product_clusters, ad_id text REFERENCES research.facebook_ads,
 retrieval_method text NOT NULL, score double precision, evidence jsonb NOT NULL,
 PRIMARY KEY(cluster_id,ad_id,retrieval_method)
);
CREATE TABLE IF NOT EXISTS research.import_checkpoints (
 dataset_version text PRIMARY KEY, archive_sha256 text NOT NULL, counts jsonb NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS research_classification_category ON research.classifications(category_id,classification_status);
CREATE INDEX IF NOT EXISTS research_versioned_order ON research.versioned_matches(cluster_id,retrieval_method,score DESC NULLS LAST,ad_id);
CREATE OR REPLACE VIEW research.effective_members AS
 SELECT cluster_id,product_id FROM research.classifications WHERE cluster_id IS NOT NULL
 UNION SELECT cm.cluster_id,cm.product_id FROM research.product_cluster_members cm
 WHERE NOT EXISTS(SELECT 1 FROM research.classifications l WHERE l.product_id=cm.product_id);
CREATE OR REPLACE VIEW research.effective_matches AS
 SELECT m.cluster_id,m.ad_id,m.semantic_score,m.fuzzy_score,m.evidence,'legacy'::text AS retrieval_method,m.semantic_score AS retrieval_score
 FROM research.product_ad_matches m JOIN research.product_clusters c USING(cluster_id) WHERE c.dataset_version IS NULL
 UNION ALL SELECT cluster_id,ad_id,CASE WHEN retrieval_method='v8_semantic_and_text' THEN (evidence->>'semantic_cosine')::float8 ELSE NULL END,NULL::float8,
 evidence || jsonb_build_object('semantic_evidence_text',evidence->>'text_snippet'),retrieval_method,score FROM research.versioned_matches;
