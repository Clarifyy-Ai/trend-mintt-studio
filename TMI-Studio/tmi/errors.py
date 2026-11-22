"""Errors the desk raises instead of guessing a result."""


class TMIError(Exception):
    """Base error. Messages must stay free of secrets."""


class ApprovalRequired(TMIError):
    """A paid call or a render was attempted without an owner grant."""


class BudgetExceeded(TMIError):
    """The safety budget cannot cover the estimate."""


class ProviderModeError(TMIError):
    """Outbound HTTP is refused while the desk is in mock mode."""


class MissingCredential(TMIError):
    """A live call needs a key that is not in the local environment."""


class PrivacyError(TMIError):
    """YouTube upload was not explicitly private."""


class ProviderError(TMIError):
    """The provider returned an error or an unusable body. Nothing was invented."""


class RenderError(TMIError):
    """FFmpeg or ffprobe failed."""


class NotFound(TMIError):
    """An episode, agent, or job id does not exist."""
