-- Offline migration, executed inside one transaction with writers stopped.
CREATE TABLE galpi_vector_pool (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 owner text NOT NULL, contract text NOT NULL, digest bytea NOT NULL, payload bytea NOT NULL,
 UNIQUE(owner,contract,digest), CHECK (digest=sha256(payload))
);
ALTER TABLE blocks ADD COLUMN vector_id bigint REFERENCES galpi_vector_pool(id);
ALTER TABLE record_vectors ADD COLUMN vector_id bigint REFERENCES galpi_vector_pool(id);
CREATE INDEX block_payload ON blocks(vector_id) WHERE vector_id IS NOT NULL;
CREATE INDEX record_payload ON record_vectors(vector_id) WHERE vector_id IS NOT NULL;

-- A non-null empty marker preserves existing pending-vector triggers. Readers
-- get the original bytea through the views, including legacy inline values.
CREATE VIEW galpi_read_blocks WITH (security_invoker=true) AS
 SELECT b.id,b.source,b.n,b.loc,b.body,b.structure,coalesce(p.payload,b.vec) AS vec,
        b.vec_contract,b.vec_digest,b.vec_plain,b.rowid
 FROM blocks b LEFT JOIN galpi_vector_pool p ON p.id=b.vector_id;
CREATE VIEW galpi_read_records WITH (security_invoker=true) AS
 SELECT r.owner,r.record,r.fingerprint,coalesce(p.payload,r.vec) AS vec,r.contract,r.rowid
 FROM record_vectors r LEFT JOIN galpi_vector_pool p ON p.id=r.vector_id;

CREATE FUNCTION galpi_intern_vector() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE account text; model text; fingerprint bytea; found_id bigint; matches boolean;
BEGIN
 IF TG_TABLE_NAME='blocks' THEN
   SELECT owner INTO account FROM sources WHERE id=NEW.source;
   model:=NEW.vec_contract;
 ELSE
   account:=NEW.owner;
   model:=NEW.contract;
 END IF;
 NEW.vector_id:=NULL;
 IF NEW.vec IS NULL OR length(NEW.vec)<256 OR nullif(account,'') IS NULL OR nullif(model,'') IS NULL THEN
   RETURN NEW;
 END IF;
 fingerprint:=sha256(NEW.vec);
 SELECT id, payload=NEW.vec INTO found_id,matches FROM galpi_vector_pool
 WHERE owner=account AND contract=model AND digest=fingerprint;
 IF found_id IS NULL THEN
   INSERT INTO galpi_vector_pool(owner,contract,digest,payload)
   VALUES(account,model,fingerprint,NEW.vec) RETURNING id INTO found_id;
 ELSIF NOT matches THEN
   RAISE EXCEPTION 'vector digest mismatch';
 END IF;
 NEW.vector_id:=found_id;
 NEW.vec:=''::bytea;
 RETURN NEW;
END $$;

CREATE FUNCTION galpi_release_vector() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF OLD.vector_id IS NOT NULL AND (TG_OP='DELETE' OR NEW.vector_id IS DISTINCT FROM OLD.vector_id) THEN
   DELETE FROM galpi_vector_pool WHERE id=OLD.vector_id
   AND NOT EXISTS (SELECT 1 FROM blocks WHERE vector_id=OLD.vector_id)
   AND NOT EXISTS (SELECT 1 FROM record_vectors WHERE vector_id=OLD.vector_id);
 END IF;
 RETURN NULL;
END $$;

CREATE TRIGGER intern_payload BEFORE INSERT OR UPDATE OF vec ON blocks
 FOR EACH ROW EXECUTE FUNCTION galpi_intern_vector();
CREATE TRIGGER intern_payload BEFORE INSERT OR UPDATE OF vec ON record_vectors
 FOR EACH ROW EXECUTE FUNCTION galpi_intern_vector();
CREATE TRIGGER release_payload AFTER UPDATE OR DELETE ON blocks
 FOR EACH ROW EXECUTE FUNCTION galpi_release_vector();
CREATE TRIGGER release_payload AFTER UPDATE OR DELETE ON record_vectors
 FOR EACH ROW EXECUTE FUNCTION galpi_release_vector();

-- A standalone change of account, source or contract must move the reference
-- too. Do not reuse the old payload if the same command supplied a replacement.
CREATE FUNCTION galpi_move_vector() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_TABLE_NAME='sources' THEN
   UPDATE blocks b SET vec=p.payload FROM galpi_vector_pool p
    WHERE b.source=NEW.id AND p.id=b.vector_id;
 ELSIF NEW.vector_id IS NOT NULL AND NEW.vector_id=OLD.vector_id THEN
   IF TG_TABLE_NAME='blocks' THEN
     UPDATE blocks b SET vec=p.payload FROM galpi_vector_pool p
      WHERE b.id=NEW.id AND p.id=b.vector_id;
   ELSE
     UPDATE record_vectors r SET vec=p.payload FROM galpi_vector_pool p
      WHERE r.rowid=NEW.rowid AND p.id=r.vector_id;
   END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER move_source_payload AFTER UPDATE OF owner ON sources
 FOR EACH ROW WHEN (OLD.owner IS DISTINCT FROM NEW.owner) EXECUTE FUNCTION galpi_move_vector();
CREATE TRIGGER move_block_payload AFTER UPDATE OF source,vec_contract ON blocks
 FOR EACH ROW WHEN (OLD.source IS DISTINCT FROM NEW.source OR OLD.vec_contract IS DISTINCT FROM NEW.vec_contract)
 EXECUTE FUNCTION galpi_move_vector();
CREATE TRIGGER move_record_payload AFTER UPDATE OF owner,contract ON record_vectors
 FOR EACH ROW WHEN (OLD.owner IS DISTINCT FROM NEW.owner OR OLD.contract IS DISTINCT FROM NEW.contract)
 EXECUTE FUNCTION galpi_move_vector();

UPDATE blocks SET vec=vec WHERE vec IS NOT NULL;
UPDATE record_vectors SET vec=vec WHERE vec IS NOT NULL;

-- The ON CONFLICT statement snapshot predates its own BEFORE INSERT trigger.
-- A volatile read sees the row just interned by that trigger.
CREATE FUNCTION galpi_expand_vector(bigint) RETURNS bytea LANGUAGE plpgsql VOLATILE STRICT
SET search_path FROM CURRENT AS $$
DECLARE result bytea;
BEGIN
  SELECT payload INTO STRICT result FROM galpi_vector_pool WHERE id=$1;
  RETURN result;
END $$;
