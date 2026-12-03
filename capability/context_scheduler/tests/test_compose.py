"""The conversation process decides which memory rows the model sees."""

from capability.context_scheduler.compose import model_body


def test_the_body_keeps_the_prompts_and_the_question() -> None:
    body = model_body(
        "You are the linope agent.\n\nUse the read tool.",
        "请你详细分析桌面上的Linope项目",
        [
            {"kind": "system", "real": "system", "content": "You are the linope agent."},
            {"kind": "user", "content": "上一句"},
        ],
    )
    messages = body["messages"]
    assert messages[0] == {
        "role": "system",
        "content": "You are the linope agent.\n\nUse the read tool.",
    }
    assert messages[1] == {"role": "user", "content": "上一句"}
    assert messages[-1]["content"] == "请你详细分析桌面上的Linope项目"
