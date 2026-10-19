"""add stat triggers for knowledge chunk/file counts

Revision ID: g2h3i4j5k6l7
Revises: f1a2b3c4d5e6
Create Date: 2026-10-17 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "g2h3i4j5k6l7"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


TRIGGER_FUNC_CHUNK_COUNT = """
CREATE OR REPLACE FUNCTION trg_update_kb_chunk_count() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE knowledge_bases SET chunk_count = COALESCE(chunk_count, 0) + 1
        WHERE id = NEW.kb_id;
    ELSIF TG_OP = 'UPDATE' THEN
        IF OLD.is_deleted IS DISTINCT FROM NEW.is_deleted THEN
            IF NEW.is_deleted = TRUE AND OLD.is_deleted = FALSE THEN
                UPDATE knowledge_bases SET chunk_count = GREATEST(COALESCE(chunk_count, 0) - 1, 0)
                WHERE id = NEW.kb_id;
            ELSIF NEW.is_deleted = FALSE AND OLD.is_deleted = TRUE THEN
                UPDATE knowledge_bases SET chunk_count = COALESCE(chunk_count, 0) + 1
                WHERE id = NEW.kb_id;
            END IF;
        END IF;
        IF OLD.file_id IS DISTINCT FROM NEW.file_id AND NEW.file_id IS NOT NULL THEN
            UPDATE knowledge_files SET chunk_count = COALESCE(chunk_count, 0) + 1
            WHERE id = NEW.file_id;
        END IF;
    ELSIF TG_OP = 'DELETE' THEN
        IF OLD.is_deleted = FALSE THEN
            UPDATE knowledge_bases SET chunk_count = GREATEST(COALESCE(chunk_count, 0) - 1, 0)
            WHERE id = OLD.kb_id;
        END IF;
        IF OLD.file_id IS NOT NULL THEN
            UPDATE knowledge_files SET chunk_count = GREATEST(COALESCE(chunk_count, 0) - 1, 0)
            WHERE id = OLD.file_id;
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGER_FUNC_FILE_COUNT = """
CREATE OR REPLACE FUNCTION trg_update_kb_file_count() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE knowledge_bases SET file_count = COALESCE(file_count, 0) + 1
        WHERE id = NEW.kb_id;
    ELSIF TG_OP = 'UPDATE' THEN
        IF OLD.status IS DISTINCT FROM NEW.status THEN
            IF NEW.status = 'deleted' AND OLD.status != 'deleted' THEN
                UPDATE knowledge_bases SET file_count = GREATEST(COALESCE(file_count, 0) - 1, 0)
                WHERE id = NEW.kb_id;
            ELSIF NEW.status != 'deleted' AND OLD.status = 'deleted' THEN
                UPDATE knowledge_bases SET file_count = COALESCE(file_count, 0) + 1
                WHERE id = NEW.kb_id;
            END IF;
        END IF;
    ELSIF TG_OP = 'DELETE' THEN
        IF OLD.status != 'deleted' THEN
            UPDATE knowledge_bases SET file_count = GREATEST(COALESCE(file_count, 0) - 1, 0)
            WHERE id = OLD.kb_id;
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
