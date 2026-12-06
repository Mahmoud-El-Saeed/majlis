"""Internal knowledge-pipeline output errors (never user-facing details)."""


class MappingOutputError(Exception):
    """The linking model's structured output was unusable; the mapping job
    fails with a catalogued knowledge error code instead of a raw message."""
