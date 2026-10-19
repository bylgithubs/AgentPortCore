CREATE SCHEMA IF NOT EXISTS agentmesh;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agentmesh TO agentmesh;
GRANT ALL ON SCHEMA product_a TO agentmesh;
GRANT ALL ON DATABASE agentmesh TO agentmesh;

ALTER DATABASE agentmesh SET search_path TO agentmesh, public;