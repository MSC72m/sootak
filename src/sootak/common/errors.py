class SootakError(Exception):
    code = "SOOTAK_ERROR"
    status_code = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFoundError(SootakError):
    code = "NOT_FOUND"
    status_code = 404


class ConflictError(SootakError):
    code = "CONFLICT"
    status_code = 409


class ValidationError(SootakError):
    code = "VALIDATION_ERROR"
    status_code = 400


class UnauthorizedError(SootakError):
    code = "UNAUTHORIZED"
    status_code = 401


class ForbiddenError(SootakError):
    code = "FORBIDDEN"
    status_code = 403


class InternalError(SootakError):
    code = "INTERNAL_ERROR"
    status_code = 500
