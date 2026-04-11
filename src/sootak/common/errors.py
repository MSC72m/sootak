class SootakError(Exception):
    code = "SOOTAK_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFoundError(SootakError):
    code = "NOT_FOUND"


class ConflictError(SootakError):
    code = "CONFLICT"


class ValidationError(SootakError):
    code = "VALIDATION_ERROR"
