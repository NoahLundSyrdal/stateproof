from .agent_linux import AgentLinux
from .dbos_runtime import DBOSBestPractice, DBOSDefault
from .langgraph_best_practice import LangGraphBestPractice
from .langgraph_sqlite import LangGraphDefault
from .openai_agents_runtime import OpenAIAgentsBestPractice, OpenAIAgentsDefault
from .process_baseline import ProcessBaseline
from .reference import Reference
from .restate_runtime import RestateBestPractice, RestateDefault
from .temporal_local import TemporalLocal
from .temporal_space import TemporalSpace

ADAPTERS = {
    adapter.name: adapter
    for adapter in (ProcessBaseline, LangGraphDefault, LangGraphBestPractice, AgentLinux, Reference,
                    TemporalLocal, TemporalSpace, DBOSDefault, DBOSBestPractice,
                    OpenAIAgentsDefault, OpenAIAgentsBestPractice, RestateDefault, RestateBestPractice)
}
