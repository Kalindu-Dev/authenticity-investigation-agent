"""Expected operational failures surfaced at application boundaries."""


class AIAError(Exception):
    """An actionable application error."""


class ConfigurationError(AIAError):
    pass


class CollectionError(AIAError):
    pass


class BudgetExceeded(AIAError):
    pass


class EvidenceError(AIAError):
    pass


class AgentError(AIAError):
    pass
