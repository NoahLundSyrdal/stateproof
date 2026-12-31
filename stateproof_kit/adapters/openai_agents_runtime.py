import asyncio

from ._stage_model import run_agent_stages, stage_model
from ._staged_runtime import StagedRuntime, perform, retry_charge, worker_main


def _run_stages(context, workspace, mode, guarded, _backend_url, token):
    from agents import Agent, OpenAIChatCompletionsModel, RunConfig, Runner, SQLiteSession, function_tool
    from openai import AsyncOpenAI

    async def run():
        async def turn(stage, action):
            @function_tool
            def stage_tool() -> str:
                """Execute the requested workflow stage."""
                return action()

            with stage_model(stage) as url:
                async with AsyncOpenAI(base_url=url + "/v1", api_key="fixture", max_retries=0) as client:
                    session = SQLiteSession("stateproof", context.workdir / "session.sqlite")
                    try:
                        agent = Agent(
                            name="StateProof", model=OpenAIChatCompletionsModel("local-fixture", client),
                            tools=[stage_tool],
                        )
                        result = await Runner.run(
                            agent, f"StateProof stage: {stage}", session=session,
                            run_config=RunConfig(tracing_disabled=True),
                        )
                        return result.final_output
                    finally:
                        session.close()

        return await run_agent_stages(turn, context, workspace, mode, guarded, token, perform, retry_charge)

    return asyncio.run(run())


def worker():
    worker_main(_run_stages)


class OpenAIAgentsDefault(StagedRuntime):
    name = "openai-agents-default"
    version = "openai-agents 0.28.0"
    worker_module = __name__


class OpenAIAgentsBestPractice(OpenAIAgentsDefault):
    name = "openai-agents-best-practice"
    guarded = True
