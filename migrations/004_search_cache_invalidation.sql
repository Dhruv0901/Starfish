-- Step 3.4. A stored search answer is only reused while the catalogue generation it was built from is still current.
-- 003 moves that generation for products, branded_products and listings. Vectors decide readiness and similarity
-- results too, so a change to them must also be visible, even when no row they describe has changed.
CREATE TRIGGER au_concept_vector_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON product_embeddings
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();
CREATE TRIGGER au_branded_vector_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON branded_embeddings
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();
CREATE TRIGGER au_vector_version_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON embedding_version
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();

-- Tells the API that these triggers exist, and which database it is reading: generations restart in a new database.
-- Covered by the SELECT the API role already has on this table. After restoring or copying a database, or resetting its
-- generation, give it a new value (docs/step-3.4-search-cache.md).
ALTER TABLE au_index_state ADD COLUMN cache_namespace uuid NOT NULL DEFAULT gen_random_uuid();
