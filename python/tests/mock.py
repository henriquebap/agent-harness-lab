"""A scripted stand-in for messages.create: returns real SDK Message objects in order."""
import copy

from anthropic.types import Message


def text(t: str) -> dict:
    return {"content": [{"type": "text", "text": t}], "stop_reason": "end_turn"}


def tool_use(*calls: tuple[str, dict]) -> dict:
    return {
        "content": [{"type": "tool_use", "id": f"tu_{name}_{i}", "name": name, "input": args}
                    for i, (name, args) in enumerate(calls)],
        "stop_reason": "tool_use",
    }


def scripted(responses: list[dict]):
    calls: list[dict] = []

    async def create(**params):
        calls.append(copy.deepcopy(params))
        if len(calls) > len(responses):
            raise RuntimeError("mock ran out of scripted responses")
        r = responses[len(calls) - 1]
        return Message.model_validate({
            "id": f"msg_{len(calls)}", "type": "message", "role": "assistant", "model": "mock-model",
            "content": r["content"], "stop_reason": r["stop_reason"], "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100,
                      "cache_creation_input_tokens": 0},
        })

    return create, calls
