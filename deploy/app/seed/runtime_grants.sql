GRANT USAGE ON SCHEMA agent_runtime TO kurumi_agent;
GRANT SELECT ON agent_runtime.schema_migration TO kurumi_agent;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_runtime.task_projection TO kurumi_agent;
GRANT SELECT, INSERT, DELETE ON agent_runtime.turn_event TO kurumi_agent;
GRANT USAGE ON SCHEMA agent_runtime TO kurumi_agent_audit;
GRANT SELECT ON agent_runtime.task_projection, agent_runtime.turn_event TO kurumi_agent_audit;
