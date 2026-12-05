from osa.domain import StructuralModel


class ResultService:
    def __init__(self, model: StructuralModel) -> None:
        self.model = model

    def current(self):
        if getattr(self.model, "_analysis_results_outdated", False):
            return list(self.model.analysis_results)
        return [result for result in self.model.analysis_results if result.model_revision == self.model.revision]

    def active_group(self):
        """Current combination results belonging to the selected action group."""
        combinations = self.model.load_combinations
        return [
            result for result in self.current()
            if result.load_reference in combinations
            and combinations[result.load_reference].action_group in (None, self.model.selected_action_group)
        ]
