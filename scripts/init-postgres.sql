CREATE SCHEMA IF NOT EXISTS langgraph_pg;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA langgraph_pg TO agentmesh;
GRANT ALL ON SCHEMA product_a TO agentmesh;
GRANT ALL ON DATABASE agentmesh TO agentmesh;

ALTER DATABASE agentmesh SET search_path TO langgraph_pg, public;
