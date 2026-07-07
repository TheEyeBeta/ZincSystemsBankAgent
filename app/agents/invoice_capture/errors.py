class InvoiceCaptureError(Exception):
    """Base error for the invoice capture agent."""


class IngestionError(InvoiceCaptureError):
    """Raised when an input file cannot be parsed."""


class RetryableIntegrationError(InvoiceCaptureError):
    """Raised by the local delivery stub when a retry should be attempted."""
