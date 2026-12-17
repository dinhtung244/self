ALTER TABLE research.tiktok_products ADD COLUMN IF NOT EXISTS source_groups text[];
CREATE TABLE IF NOT EXISTS research.classification_reviews (
 product_id text PRIMARY KEY REFERENCES research.tiktok_products,
 classification_status text NOT NULL CHECK(classification_status IN ('candidate_assigned','category_only_candidate','unknown','outside_scope_suspect')),
 category_id text REFERENCES research.categories,
 family text, reason text NOT NULL, original_label jsonb NOT NULL,
 reviewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE VIEW research.effective_classifications AS
 SELECT l.product_id,
 CASE WHEN r.product_id IS NOT NULL AND NOT l.verified THEN r.classification_status ELSE l.classification_status END AS classification_status,
 CASE WHEN r.product_id IS NOT NULL AND NOT l.verified THEN r.category_id ELSE l.category_id END AS category_id,
 CASE WHEN r.product_id IS NOT NULL AND NOT l.verified THEN NULL ELSE l.cluster_id END AS cluster_id,
 CASE WHEN r.product_id IS NOT NULL AND NOT l.verified THEN r.family ELSE l.family END AS family,
 l.verified,l.evidence,l.dataset_version,
 CASE WHEN NOT l.verified THEN r.reason END AS review_reason
 FROM research.classifications l LEFT JOIN research.classification_reviews r USING(product_id);
CREATE OR REPLACE VIEW research.effective_members AS
 SELECT cluster_id,product_id FROM research.effective_classifications WHERE cluster_id IS NOT NULL
 UNION SELECT cm.cluster_id,cm.product_id FROM research.product_cluster_members cm
 WHERE NOT EXISTS(SELECT 1 FROM research.classifications l WHERE l.product_id=cm.product_id);
