
from strands.hooks import (
    HookProvider,
    HookRegistry,
    BeforeModelCallEvent,
    AfterModelCallEvent,
    BeforeToolCallEvent,
    AfterToolCallEvent,
)

from src.storage.database import record_event


class EventLogger(HookProvider):

    def __init__(self, cycle_id):
        self.cycle_id = cycle_id

    def register_hooks(self, registry: HookRegistry) -> None:
        registry.add_callback(
            BeforeModelCallEvent,
            self.before_model_call
        )

        registry.add_callback(
            AfterModelCallEvent,
            self.after_model_call
        )

        registry.add_callback(
            BeforeToolCallEvent,
            self.before_tool_call
        )

        registry.add_callback(
            AfterToolCallEvent,
            self.after_tool_call
        )

    def before_model_call(self, event: BeforeModelCallEvent):
        record_event(
            self.cycle_id,
            "model_call_started",
            {
                "projected_input_tokens": event.projected_input_tokens
            }
        )

    def after_model_call(self, event: AfterModelCallEvent):
        if event.exception:
            payload = {
                "status": "failed",
                "error": str(event.exception),
                "attempt": event.attempt_count
            }
        else:
            payload = {
                "status": "completed",
                "stop_reason": event.stop_response.stop_reason,
                "response": event.stop_response.message
            }

        record_event(
            self.cycle_id,
            "model_call_completed",
            payload
        )

    def before_tool_call(self, event: BeforeToolCallEvent):
        record_event(
            self.cycle_id,
            "tool_call_started",
            {
                "tool": event.tool_use["name"],
                "input": event.tool_use.get("input", {})
            }
        )

    def after_tool_call(self, event: AfterToolCallEvent):
        record_event(
            self.cycle_id,
            "tool_call_completed",
            {
                "tool": event.tool_use["name"],
                "result": str(event.result),
                "duration_seconds": event.duration,
                "cancel_message": event.cancel_message
            }
        )
