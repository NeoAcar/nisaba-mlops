class NisabaError(Exception):
    """Base class for errors that are safe to show to the user or the assistant."""

    status_code = 400


class InvalidInput(NisabaError):
    status_code = 422


class NotFound(NisabaError):
    status_code = 404


class Conflict(NisabaError):
    status_code = 409


class Unavailable(NisabaError):
    """An upstream source (weather API, model files, LLM) cannot answer right now."""

    status_code = 503
