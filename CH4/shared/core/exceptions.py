class SharedException(Exception):
    status_code = 500
    code = "SHARED_ERROR"

    def __init__(self, message: str, details=None):
        super().__init__(message)
        self.message = message
        self.details = details


class NotFoundError(SharedException):
    status_code = 404
    code = "NOT_FOUND"


class BadRequestError(SharedException):
    status_code = 400
    code = "BAD_REQUEST"


class ExternalServiceError(SharedException):
    status_code = 502
    code = "EXTERNAL_SERVICE_ERROR"
