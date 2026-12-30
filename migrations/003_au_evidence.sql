-- Existing supplied/rechecked dates describe this observation, not the item ID forever.
CREATE TABLE listing_history (
    revision bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retailer text NOT NULL,
    retailer_item_id text NOT NULL,
    replaced_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    previous jsonb NOT NULL
);
CREATE INDEX listing_history_item ON listing_history (retailer, retailer_item_id, revision);

CREATE FUNCTION record_listing_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO listing_history (retailer, retailer_item_id, previous)
        VALUES (OLD.retailer, OLD.retailer_item_id, to_jsonb(OLD));
    RETURN NULL;
END $$;
CREATE TRIGGER archive_listing AFTER UPDATE OR DELETE ON listings
    FOR EACH ROW EXECUTE FUNCTION record_listing_observation();

-- Transactional invalidation, including updates from another connection or a manual correction.
-- Readers never publish an index built inside a transaction.
CREATE TABLE au_index_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    generation bigint NOT NULL DEFAULT 1
);
INSERT INTO au_index_state DEFAULT VALUES;
CREATE FUNCTION invalidate_au_index() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE au_index_state SET generation = generation + 1;
    RETURN NULL;
END $$;
CREATE TRIGGER au_concept_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON products
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();
CREATE TRIGGER au_product_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON branded_products
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();
CREATE TRIGGER au_listing_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON listings
    FOR EACH STATEMENT EXECUTE FUNCTION invalidate_au_index();
