"""Process-local service for the CLI and an eventual Streamlit client."""

from threading import Lock
from uuid import uuid4

from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from .agent import build_graph
from .manifest import RunManifest
from .reporting import save_reports


class ScoutService:
    def __init__(self, model, jobs, settings, *, store=None, synthetic=False):
        self.store = store if store is not None else InMemoryStore()
        self.graph = build_graph(model, jobs, settings, store=self.store)
        self._runs = {}
        self._registry_lock = Lock()
        self._concurrency = settings.analysis_concurrency
        self._synthetic = synthetic

    def _config(self, run_id):
        if run_id not in self._runs:
            raise KeyError(f"Unknown run ID {run_id}")
        return {
            "configurable": {"thread_id": run_id},
            "max_concurrency": self._concurrency,
            "recursion_limit": 80,
        }

    def set_preferences(self, user_id: str, *, require_plan_approval: bool):
        if not user_id.strip() or not isinstance(require_plan_approval, bool):
            raise ValueError(
                "A user ID and a boolean approval preference are required."
            )
        self.store.put(
            ("talentatlas", "preferences", user_id),
            "research",
            {"require_plan_approval": require_plan_approval},
        )

    def get_preferences(self, user_id: str):
        item = self.store.get(("talentatlas", "preferences", user_id), "research")
        return dict(item.value) if item else {}

    def start(self, request: str, *, require_plan_approval=None, user_id=None):
        request = request.strip()
        if not request or len(request) > 4000:
            raise ValueError("Enter a hiring request of 1–4000 characters.")
        if require_plan_approval is None:
            require_plan_approval = bool(
                user_id and self.get_preferences(user_id).get("require_plan_approval")
            )
        if not isinstance(require_plan_approval, bool):
            raise TypeError("Plan approval must be a boolean.")
        run_id = str(uuid4())
        with self._registry_lock:
            lock = self._runs.setdefault(run_id, Lock())
        with lock:
            self.graph.invoke(
                {
                    "run_id": run_id,
                    "original_request": request,
                    "require_approval": require_plan_approval,
                    "synthetic": self._synthetic,
                },
                self._config(run_id),
            )
        return run_id

    def _snapshot(self, run_id):
        return self.graph.get_state(self._config(run_id))

    def get_interrupts(self, run_id):
        snapshot = self._snapshot(run_id)
        return [item.value for task in snapshot.tasks for item in task.interrupts]

    def get_status(self, run_id):
        snapshot = self._snapshot(run_id)
        if snapshot.values.get("cancelled"):
            return "cancelled"
        if snapshot.values.get("final_brief") is not None:
            return "completed"
        if any(task.interrupts for task in snapshot.tasks):
            return "paused"
        if any(task.error for task in snapshot.tasks):
            return "failed"
        return "running"

    def resume(self, run_id, response):
        config = self._config(run_id)
        with self._runs[run_id]:
            if self.get_status(run_id) != "paused":
                raise ValueError("Only paused runs can be resumed.")
            interrupts = self.get_interrupts(run_id)
            cancelling = (
                isinstance(response, dict) and response.get("action") == "cancel"
            )
            if (
                interrupts[0].get("type") != "search_plan"
                and not isinstance(response, str)
                and not cancelling
            ):
                raise ValueError("Answer clarification with text or cancel the run.")
            self.graph.invoke(Command(resume=response), config)
        return self.get_status(run_id)

    def cancel(self, run_id):
        return self.resume(run_id, {"action": "cancel"})

    def get_events(self, run_id):
        return self._snapshot(run_id).values.get("events", [])

    def get_brief(self, run_id):
        return self._snapshot(run_id).values.get("final_brief")

    def get_evidence(self, run_id):
        manifest = self._snapshot(run_id).values.get("manifest")
        return RunManifest.model_validate(manifest) if manifest else None

    def export(self, run_id, output):
        if (brief := self.get_brief(run_id)) is None:
            raise ValueError("The run has no completed brief to export.")
        return save_reports(brief, output, self.get_evidence(run_id))
