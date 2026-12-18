from alpinist.agent import Agent
from alpinist.config import Config


def test_agent_run_once_uses_demo_fixture() -> None:
    config = Config(demo_mode=True)
    agent = Agent(config=config)

    response = agent.run_once("what is demo mode?")

    assert (
        response
        == (
            "Demo mode is deterministic: prompt/response fixtures are local, and unknown "
            "prompts get a stable hash-based fallback."
        )
    )


def test_agent_run_once_bounds_and_resets_history() -> None:
    config = Config(demo_mode=True, max_history_turns=2)
    agent = Agent(config=config)

    assert agent.run_once("   ") == "Please provide a non-empty prompt."
    assert agent.history == []

    agent.run_once("turn 1")
    agent.run_once("turn 2")
    agent.run_once("turn 3")

    assert len(agent.history) == 4
    assert [entry["content"] for entry in agent.history if entry["role"] == "user"] == [
        "turn 2",
        "turn 3",
    ]

    agent.reset_history()
    assert agent.history == []
