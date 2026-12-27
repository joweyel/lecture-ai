CREATE EXTENSION IF NOT EXISTS vector;
-- BM25 for keyword search. Needs shared_preload_libraries, set in compose
CREATE EXTENSION IF NOT EXISTS pg_search;

CREATE TYPE "source_type" AS ENUM(
  'slides',
  'lecture_transcript',
  'exercise_sheet',
  'exercise_solution',
  'textbook',
  'lecture_notes',
  'paper',
  'article',
  'other'
);

CREATE TYPE "ingestion_status" AS ENUM(
  'pending',
  'extracting',
  'chunking',
  'embedding',
  'done',
  'failed'
);

CREATE TYPE "term_season" AS ENUM('winter', 'summer');

CREATE TYPE "material_role" AS ENUM('primary', 'supplementary');

CREATE TYPE "lang" AS ENUM('de', 'en');

CREATE TABLE "users" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "email" varchar(320) UNIQUE NOT NULL,
  "hashed_password" varchar(1024) NOT NULL,
  "is_active" BOOLEAN NOT NULL DEFAULT true,
  "is_superuser" BOOLEAN NOT NULL DEFAULT false,
  "is_verified" BOOLEAN NOT NULL DEFAULT false,
  "created_at" timestamptz NOT NULL DEFAULT (now())
);

CREATE TABLE "documents" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "user_id" UUID NOT NULL,
  "title" TEXT NOT NULL,
  "origin" TEXT,
  "language" lang,
  "source_type" source_type NOT NULL,
  "author" TEXT,
  "created_date" DATE,
  "file_path" TEXT NOT NULL,
  "content_hash" TEXT NOT NULL,
  "status" ingestion_status NOT NULL DEFAULT 'pending',
  "error" TEXT,
  "ingested_at" timestamptz,
  "created_at" timestamptz NOT NULL DEFAULT (now())
);

CREATE TABLE "universities" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "user_id" UUID NOT NULL,
  "name" TEXT NOT NULL,
  UNIQUE ("user_id", "name")
);

CREATE TABLE "courses" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "user_id" UUID NOT NULL,
  "university_id" UUID NOT NULL,
  "name" TEXT NOT NULL,
  "code" TEXT
);

CREATE TABLE "lecture_editions" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "course_id" UUID NOT NULL,
  "year" INTEGER NOT NULL,
  "season" term_season NOT NULL,
  "lecturer" TEXT,
  "created_at" timestamptz NOT NULL DEFAULT (now())
);

CREATE TABLE "lecture_documents" (
  "edition_id" UUID NOT NULL,
  "document_id" UUID NOT NULL,
  "role" material_role NOT NULL,
  "week" INTEGER,
  PRIMARY KEY ("edition_id", "document_id")
);

CREATE TABLE "chunks" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "document_id" UUID NOT NULL,
  "chunk_index" INTEGER NOT NULL,
  "content" TEXT NOT NULL,
  "embedding" vector (1024),
  "created_at" timestamptz NOT NULL DEFAULT (now()),
  "metadata" JSONB NOT NULL DEFAULT '{}',
  "embedding_model" TEXT,
  "token_count" INTEGER,
  "language" lang,
  CONSTRAINT "chunks_chunk_index_nonnegative" CHECK ("chunk_index" >= 0),
  CONSTRAINT "chunks_token_count_positive" CHECK (
    "token_count" IS NULL
    OR "token_count" > 0
  ),
  CONSTRAINT "chunks_embedding_model_equal" CHECK ( -- both either exist or don't exist
    ("embedding_model" IS NULL) = ("embedding" IS NULL)
  )
);

-- One row per conversation of POST /chat. Holds the two things an answer row
-- cannot: a title, written once when it starts, and ownership of the
-- conversation as a whole. The questions and answers stay in "chat_answers".
CREATE TABLE "conversations" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "user_id" UUID NOT NULL,
  "title" TEXT NOT NULL,                       -- a model names it from the first question
  "created_at" timestamptz NOT NULL DEFAULT (now())
);

-- One row per answer produced by POST /chat. Written, not read back: the model
-- never sees it. It exists so every run records what produced it, which is what
-- turns the prompt and model comparison into a query instead of a spreadsheet.
-- The retrieved chunks are referenced by id, never copied, since the text is
-- already in "chunks".
CREATE TABLE "chat_answers" (
  "id" UUID PRIMARY KEY DEFAULT (gen_random_uuid()),
  "user_id" UUID NOT NULL,
  "conversation_id" UUID,                      -- nullable only for rows predating "conversations"
  "question" TEXT NOT NULL,
  "search_query" TEXT NOT NULL,                -- what retrieval saw, after the rewrite
  "answer" TEXT NOT NULL,
  "citations" JSONB NOT NULL DEFAULT '[]'::jsonb,   -- [{chunk_id, page}]
  "retrieved_chunk_ids" UUID[] NOT NULL DEFAULT '{}',
  "retrieval_mode" TEXT NOT NULL,              -- how a search ranked: none | dense | keyword | hybrid
  "agentic" BOOLEAN NOT NULL DEFAULT FALSE,    -- whether the model drove the searching
  "model" TEXT NOT NULL,
  "temperature" REAL NOT NULL DEFAULT 0,       -- what the model sampled at
  "prompt_variant" TEXT NOT NULL,
  "normalize_query" BOOLEAN NOT NULL,          -- whether search_query was rewritten
  "rerank" BOOLEAN NOT NULL DEFAULT FALSE,     -- whether a cross encoder reordered the chunks
  "top_k" INTEGER,                             -- how many chunks the model was given, per search
  "candidates" INTEGER,                        -- how many the search ranked before cutting to top_k
  "steps" JSONB,                               -- the agent's tool calls and results, null in every other mode
  "gate" JSONB,                                -- what the sufficiency gate decided and cost, null when it did not run
  "input_tokens" INTEGER,
  "output_tokens" INTEGER,
  "latency_ms" INTEGER,
  "run_tag" TEXT,                              -- names an eval batch, null for a question asked by hand
  "created_at" timestamptz NOT NULL DEFAULT (now()),
  CONSTRAINT "chat_answers_tokens_nonnegative" CHECK (
    ("input_tokens" IS NULL OR "input_tokens" >= 0)
    AND ("output_tokens" IS NULL OR "output_tokens" >= 0)
  ),
  -- Null only on rows written before these columns existed: /chat sets both
  CONSTRAINT "chat_answers_retrieval_sizes" CHECK (
    ("top_k" IS NULL OR "top_k" > 0)
    AND ("candidates" IS NULL OR "candidates" >= "top_k")
  ),
  CONSTRAINT "chat_answers_temperature_range" CHECK ("temperature" BETWEEN 0 AND 2)
);

CREATE INDEX "chat_answers_user_created_idx" ON "chat_answers" ("user_id", "created_at" DESC);

CREATE UNIQUE INDEX "documents_user_content_hash_idx" ON "documents" ("user_id", "content_hash");

CREATE INDEX "documents_source_type_idx" ON "documents" ("source_type");

CREATE INDEX "documents_status_idx" ON "documents" ("status");

CREATE UNIQUE INDEX "courses_user_id_university_id_name_idx" ON "courses" ("user_id", "university_id", "name");

CREATE UNIQUE INDEX "lecture_editions_course_year_season_idx" ON "lecture_editions" ("course_id", "year", "season");

CREATE INDEX "lecture_documents_document_idx" ON "lecture_documents" ("document_id");

-- First column is "document_id", so a filter on it alone uses this index too
CREATE UNIQUE INDEX "chunks_document_chunk_index_idx" ON "chunks" ("document_id", "chunk_index");

-- Holds the term statistics BM25 needs and updates them on every write.
-- "content" unstemmed for exact terms, "content_en" stemmed for word forms
CREATE INDEX "chunks_bm25_idx" ON "chunks" USING bm25 (
  "id",
  "content",
  -- one option per string: the combined form parses but is read as a stemmer
  ("content"::pdb.simple('stemmer=english', 'alias=content_en'))
);

-- Approximate nearest neighbour. The eval baseline runs with
-- enable_indexscan off, so the recall gap against exact search is measurable
CREATE INDEX "chunks_embedding_idx" ON "chunks"
USING hnsw ("embedding" vector_cosine_ops);

COMMENT ON COLUMN "documents"."content_hash" IS 'Avoids reinserting identical documents';

COMMENT ON COLUMN "documents"."error" IS 'last failure reason';

COMMENT ON COLUMN "universities"."name" IS 'Name of the university';

COMMENT ON COLUMN "courses"."code" IS 'Course code of the university lecture';

COMMENT ON COLUMN "lecture_editions"."year" IS 'winter term: starting year (2019 = WS 2019/20)';

COMMENT ON COLUMN "chunks"."chunk_index" IS 'Order within the document';

COMMENT ON COLUMN "chunks"."embedding" IS 'bge-m3 dense embedding; NULL until embedded';

COMMENT ON COLUMN "chunks"."metadata" IS 'free-form extras: section, slide number, extractor info';

ALTER TABLE "documents"
ADD FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "universities"
ADD FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "courses"
ADD FOREIGN KEY ("university_id") REFERENCES "universities" ("id") DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "courses"
ADD FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "lecture_editions"
ADD FOREIGN KEY ("course_id") REFERENCES "courses" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "lecture_documents"
ADD FOREIGN KEY ("edition_id") REFERENCES "lecture_editions" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "lecture_documents"
ADD FOREIGN KEY ("document_id") REFERENCES "documents" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "conversations"
ADD FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "chat_answers"
ADD FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

-- Deleting a conversation deletes its questions and answers, which is what
-- DELETE /chat/conversations/{id} is for.
ALTER TABLE "chat_answers"
ADD FOREIGN KEY ("conversation_id") REFERENCES "conversations" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;

ALTER TABLE "chunks"
ADD FOREIGN KEY ("document_id") REFERENCES "documents" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY IMMEDIATE;
