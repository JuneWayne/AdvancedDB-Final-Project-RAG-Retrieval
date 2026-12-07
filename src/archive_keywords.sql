-- BM25 reuses the archive size and average passage length for every question.
CREATE TABLE IF NOT EXISTS archive_corpus_stats AS
    SELECT count(*) AS passage_count, avg(word_count)::double precision AS mean_length FROM passages;
-- Each posting represents one word in one passage so counting postings gives document frequency.
CREATE TABLE IF NOT EXISTS archive_term_stats AS
    SELECT word, count(*) AS passages_with_word FROM keyword_postings GROUP BY word;
-- Index term frequencies by the word that BM25 looks up.
CREATE UNIQUE INDEX IF NOT EXISTS archive_term_word ON archive_term_stats (word);
ANALYZE archive_term_stats;
