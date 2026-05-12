class HTTPException(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"HTTP {status_code}: {detail}")


class BadRequest(HTTPException):
    def __init__(self, detail: str):
        super().__init__(400, detail)


class NotFound(HTTPException):
    def __init__(self, detail: str):
        super().__init__(404, detail)


class Conflict(HTTPException):
    def __init__(self, detail: str):
        super().__init__(409, detail)
