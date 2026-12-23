"""The error of a command that did part of its work."""

lazy from ..domain.errors import Outcome

__all__ = ["PartialError"]


class PartialError(Exception):
    """Something was done and something was not.

    Attributes:
        data: What was done and what was not, to show with the error.
        outcome: What is known about the write.
    """

    def __init__(self, data: dict[str, object], *, message: str, outcome: Outcome) -> None:
        """Create the error."""
        super().__init__(message)
        self.data = data
        self.outcome = outcome
