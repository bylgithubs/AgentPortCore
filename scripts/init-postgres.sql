CREATE SCHEMA IF NOT EXISTS agenthexcore;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agenthexcore TO agenthexcore;
GRANT ALL ON SCHEMA product_a TO agenthexcore;
GRANT ALL ON DATABASE agenthexcore TO agenthexcore;

ALTER DATABASE agenthexcore SET search_path TO agenthexcore, public;